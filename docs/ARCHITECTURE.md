# Architektura i mechanizmy SudoSync (wersja 2.x)

KodiBridge by Sudoizm 2.x (dawniej SudoSync) to rozwinięcie tego samego dodatku z wersji 1.x. Sprawdzone zachowania ścieżki LIVE z 1.x realizuje obecnie silnik v2, który od wydania 2.2.0 jest jedynym silnikiem synchronizacji. Niniejszy dokument opisuje architekturę techniczną, model danych, mechanizmy współbieżności i procedury synchronizacji wtyczki **SudoSync**. Opisy szczegółów implementacyjnych mogą dotyczyć wcześniejszego wydania i należy je weryfikować wobec bieżącego kodu.

---

## 1. Architektura systemu

Cała synchronizacja działa w jednym silniku: modułowym podsystemie v2 (`sudosync_v2`). Dawny silnik 1.x (`sudosync_merge.py` i cykl LIVE v1 w `sudosync_core.py`) został usunięty; jego pliki na NAS nie są ani czytane, ani zapisywane, ani kasowane.

### 1.1. Punkty wejściowe usługi
- **`service.py` (Usługa w tle):** Główna pętla działająca w procesie Kodi jako usługa (`xbmc.service`). Monitoruje zdarzenia odtwarzacza (`Player.OnPlay`, `Player.OnStop`), biblioteki wideo (`VideoLibrary.OnUpdate`, `VideoLibrary.OnScanFinished`) oraz cyklicznie wyzwala synchronizację stanów (LIVE).
- **`default.py` (Interfejs użytkownika i akcje):** Obsługuje wywołania z menu dodatków, konfigurator pierwszego uruchomienia (Bootstrap Wizard), okno podglądu statusu, ręczne nadawanie SudoSync ID oraz sprawdzanie i instalację aktualizacji.

### 1.2. Moduły rdzenne (Core / Bootstrap)
- **`sudosync_core.py`:** Funkcje wspólne: ustawienia, dostęp VFS, wspólna konfiguracja sieci, plik `status.json`, nadawanie i wstrzykiwanie KodiBridge ID do plików `.nfo` (`assign_sudosync_ids`) oraz walidacja i instalacja paczek aktualizacji. Nie zawiera już logiki synchronizacji.
- **`sudosync_bootstrap.py`:** Realizuje kreator pierwszego uruchomienia, weryfikację dostępu do udziału sieciowego, rejestrację klienta w sieci oraz zarządzanie sieciową dzierżawą aktywnego Kodi (`active_kodi_lock.json`).

### 1.2a. Teksty interfejsu i języki (`sudosync_i18n.py`)
Każdy tekst pokazywany użytkownikowi pochodzi z `resources/language/resource.language.<język>/strings.po` i jest odczytywany przez `sudosync_i18n.tr(id, *args, **kwargs)` (`xbmcaddon.Addon().getLocalizedString`, potem `str.format`). Kodi wybiera język i sam wraca do en_gb. Poza Kodi (testy, narzędzia) tekst pochodzi z polskiego strings.po – kod nie zawiera tekstów zapasowych. Numeracja: 32000–32099 ustawienia i starsze okna, 32100–32199 `default.py`, 32200–32229 `service.py`, 32230–32239 `foreign_session.py`, 32240–32299 `sudosync_conflicts.py`, 32300–32499 `sudosync_core.py`, 32500–32699 `sudosync_bootstrap.py`. Stałe z tekstami zastąpiono numerami (`*_ID`) albo funkcjami (`sync_failure_title()`, `row_name()`), żeby język był odczytywany przy pokazaniu, a nie przy imporcie. Wpisy w dzienniku Kodi nie są tłumaczone. `tests/test_translations.py` pilnuje, że oba pliki mają te same numery, te same znaczniki `{…}` i to samo `msgid`, że każdy numer użyty w kodzie istnieje i że polski tekst w kodzie występuje tylko w wywołaniach `log(`. Nowy język: kopia `resource.language.en_gb` jako `resource.language.<kod>` z przetłumaczonymi `msgstr`.

### 1.3. Podsystem SudoSync v2 (`sudosync_v2`)
- **`SudoSyncRuntime` (`runtime.py`):** Centralny komponent orkiestrujący cykle synchronizacji, planowanie zmian (`planning.py`), generowanie i weryfikację snapshotów (`snapshot.py`) oraz uzgadnianie stanów początkowych (`initialization.py`). Przy włączonej w sieci opcji KodiBridge ID planowanie dopasowuje pozycje wyłącznie po KodiBridge ID (`sudosync`); przy wyłączonej po IMDb/TMDb/TVDb/Trakt.
- **`TransactionRunner` (`transaction.py`):** Wykonuje atomowe modyfikacje bazy danych Kodi za pośrednictwem JSON-RPC. Każda wieloetapowa operacja rejestrowana jest w dzienniku transakcji (`.journal`) z możliwością natychmiastowego wycofania (rollback) w przypadku błędu.
- **`recover_incomplete_transactions`:** Mechanizm automatycznego odzyskiwania spójności po awarii (crash recovery). Przy starcie usługi skanuje profil w poszukiwaniu przerwanych dzienników transakcji i doprowadza je do stanu spójnego. Pozycje zmienione w Kodi od chwili przerwania oraz usunięte z biblioteki (Kodi odpowiada na odczyt szczegółów błędem -32602 „Invalid params”) są pomijane bez zapisu (aktualna wartość w Kodi wygrywa), więc przerwany zapis nie blokuje synchronizacji na stałe.
- **Wersje po odzyskaniu (od 2.5.0):** transakcja, którą trzeba było odzyskać, nie opublikowała swojego wyniku. Dziennik przechowuje więc dla każdej pozycji wersje docelowe z planu (`target_versions`), odzyskiwanie zwraca je z pozycjami, które zostały zapisane (`applied`), a pierwszy snapshot zbudowany po odzyskaniu dostaje je z powrotem (`planning.adopt_recovered_versions`) — tylko dla pól, które nadal mają wartość z transakcji. Bez tego zapisy z migawek innych Kodi wyglądałyby jak świeże lokalne edycje z nowszym zegarem niż ich źródło i mogłyby cofnąć zmianę wykonaną na innym Kodi w czasie od przerwania do odzyskania. Dopóki własna transakcja czeka na odzyskanie, publikacja w trakcie odtwarzania jest odraczana (`publish_local_snapshot` → `deferred`, `recovery_pending`).
- **Magazyn transakcji (`transaction_store.py`):** dziennik do 64 pozycji jest przepisywany w całości po każdym kroku, jak dotąd; większy — tylko gdy zmienia się jego stan, a postęp pojedynczych pozycji trafia do małych plików `transactions/journals/journal-<sesja>.<nr>.json` (do 2.5.0 przepisywanie całego dziennika po każdej pozycji kosztowało I/O rosnące z kwadratem liczby pozycji). Zgubiony albo uszkodzony plik postępu oznacza tylko to, że odzyskiwanie sprawdza dane pozycje z Kodi jeszcze raz. Pliki transakcji (kopie, dzienniki, pliki postępu) są usuwane po 7 dniach, z wyjątkiem transakcji wskazanej przez znacznik aktywnej operacji; jeden przebieg na godzinę ogląda najwyżej 40 dotąd nieznanych transakcji (do 2.5.0 nie były usuwane nigdy).
- **Limit dokumentu JSON (`storage.document_limit_bytes`):** 8 MiB, a dla większych bibliotek 4 KiB na rekord limitu biblioteki. Do 2.5.0 limit był stały (8 MiB), więc biblioteka powyżej około 8 900 pozycji nie mogła opublikować snapshotu ani zapisać kopii przed transakcją.
- **`foreign_session.py`:** Opis niedokończonej operacji innego Kodi (znacznik `transactions/active-operation.json` z cudzym identyfikatorem klienta). Usługa pokazuje go raz na uruchomienie (nie w trakcie odtwarzania) z nazwą urządzenia ze snapshotu `clients/` i czasem rozpoczęcia; znacznika nigdy nie przejmuje.
- **`KodiJsonRpcAdapter` (`kodi_rpc.py`):** Izoluje komunikację z oficjalnym API JSON-RPC Kodi. Zawiera zabezpieczenia specyficzne dla wersji (np. eliminacja błędu `-32602: Invalid params` w Kodi 21 poprzez pominięcie parametru `sort` w zapytaniu `VideoLibrary.GetEpisodes` i deterministyczne sortowanie w Pythonie) oraz wzbogacanie metadanych o identyfikatory z plików `.nfo`.

---

## 2. Mechanizmy współbieżności i blokady ochronne

### 2.1. Strażnik pojedynczego aktywnego Kodi w sieci (`active_kodi_lock.json`)
W celu uniknięcia konfliktów zapisu w środowisku współdzielonego zasobu sieciowego (SMB/NFS), SudoSync realizuje model pracy jednego aktywnego urządzenia:
- W katalogu systemowym udziału (`<base_path>/.KodiBridge/system/`, do wersji 2.2.11 `.SudoSync`) tworzony jest plik dzierżawy `active_kodi_lock.json`.
- **Kolejność przy starcie (od 2.2.15):** dzierżawa jest najpierw tylko odczytywana, zaraz po ustaleniu folderu wspólnego, przed testem zapisu, przejściem z `.SudoSync`, kreatorami konfiguracji i kontrolą wersji (która może zapisać `min_addon_version`). Przy przejściu z `.SudoSync` sprawdzane są oba foldery. Własna dzierżawa jest zapisywana dopiero po kontroli wersji.
- **Dzierżawa czasowa (TTL):** Ważność dzierżawy wynosi 180 sekund. Od 2.2.16 wiek cudzej dzierżawy jest liczony według zegara NAS-a: czas modyfikacji pliku blokady porównywany z czasem świeżo zapisanego pliku próbnego `clock_probe_<id klienta>.tmp` (usuwanego od razu), więc różnice zegarów urządzeń nie mają znaczenia. Gdy czasu pliku nie da się odczytać, porównywane są zegary urządzeń, a dzierżawa z datą z przyszłości dalszej niż TTL nie jest uznawana za aktywną.
- **Właściciel zamiast wieku (od 2.5.0):** przy odświeżaniu dzierżawy liczy się tylko właściciel. Dzierżawa wskazująca inne Kodi kończy odświeżanie wynikiem `False` niezależnie od swojej daty, a własna jest odświeżana bez porównywania wieku. Do 2.5.0 wiek był porównywany także przy odświeżaniu, więc przy rozjechanych zegarach urządzeń odświeżanie potrafiło uznać własną dzierżawę za wygasłą albo cudzą za ważną. Wiek liczony zegarem NAS-a służy już tylko przy starcie do rozstrzygnięcia, czy cudza dzierżawa wygasła.
- **Nieczytelna blokada (od 2.2.16):** przy starcie plik blokady uszkodzony albo nieczytelny jest odczytywany ponownie (3 próby co 5 s); potem start zostaje zatrzymany z komunikatem. Brak pliku oznacza wolną dzierżawę.
- **Sprawdzenie po zapisie (od 2.2.16):** po zapisaniu własnej dzierżawy usługa odczytuje ją ponownie po 2 s; jeśli należy już do innego Kodi (dwa Kodi uruchomione jednocześnie), ustępuje.
- **Zmiana folderu w konfiguratorze (od 2.2.16):** zwolnienie dzierżawy starego folderu i zapis nowej ścieżki następują dopiero po sprawdzeniu dzierżawy w nowym folderze.
- **Odświeżanie pulsu (Heartbeat):** Aktywna usługa odświeża dzierżawę co 60 sekund (`refresh_network_active_kodi_lease`). Chwilowy błąd odświeżania jest pomijany, ale gdy od ostatniego udanego odświeżenia minie TTL, usługa traci dzierżawę (od 2.2.16; patrz „Awaria folderu” niżej). Nadawanie KodiBridge ID po skanowaniu działa w pętli usługi, więc od 2.3.2 samo odświeża dzierżawę co 60 sekund (`keep_alive` w `_assign_ids_after_scan`); utrata dzierżawy przerywa nadawanie. Od 2.5.0 wątek w tle (`_LeaseHeartbeat`) odświeża dzierżawę także podczas każdego innego długiego kroku pętli (duża transakcja, okno postępu, publikacja snapshotu), a utrata dzierżawy w trakcie kroku przerywa cykl bez okna błędu i bez wpisu o błędzie w `status.json`.
- **Awaria folderu współdzielonego (od 2.5.0):** gdy odświeżanie nie udaje się dłużej niż TTL, usługa nie kończy się do restartu Kodi, tylko pokazuje jedno powiadomienie i co 30 s sprawdza folder; gdy znów odpowiada, odzyskuje dzierżawę i wraca do synchronizacji. Jeśli po powrocie folderu dzierżawę trzyma inne Kodi albo wymagana jest nowsza wersja wtyczki, usługa kończy się jak dotąd. Do 2.5.0 każda przerwa dłuższa niż 3 minuty kończyła usługę do następnego uruchomienia Kodi.
- Jeśli inne urządzenie Kodi posiada aktywną dzierżawę, nowo uruchomione Kodi wstrzymuje wykonywanie operacji sieciowych. Po wygaśnięciu TTL (np. po nagłym zaniku zasilania poprzedniego urządzenia) dzierżawa może zostać bezpiecznie przejęta.
- Podczas każdego odświeżenia sprawdzana jest także minimalna wersja wtyczki (`min_addon_version`). Jeśli wersja na NAS jest wyższa niż lokalna, dzierżawa zostaje przerwana i od razu pojawia się propozycja aktualizacji (podczas odtwarzania po zatrzymaniu filmu). Po odmowie usługa nie synchronizuje do następnego uruchomienia Kodi.
- Przy normalnym zamykaniu Kodi lub zatrzymaniu wtyczki dzierżawa jest natychmiast zwalniana w bloku `finally`.

### 2.2. Lokalna blokada usługi (`local_service_guard.py`)
Zabezpiecza przed jednoczesnym uruchomieniem więcej niż jednej instancji usługi w tle w ramach tego samego profilu Kodi:
- Atomowe utworzenie pliku blokady `service.lock` z flagami `os.O_CREAT | os.O_EXCL`.
- Zwolnienie blokady realizowane w bloku `try/finally` funkcji `run_service_guarded` oraz zabezpieczone procedurą `atexit`.

### 2.3. Blokada nadawania identyfikatorów (`assign_ids.lock`)
Chroni procedurę skanowania biblioteki i nadawania identyfikatorów SudoSync ID przed równoległym wywołaniem (np. automatycznym w tle i ręcznym z GUI):
- Blokada tworzona lokalnie oraz na udziale sieciowym z czasem ważności TTL = 1800 sekund.
- Własność blokady (od 2.3.2): plik lokalny zapisany przez inny proces niż bieżące Kodi (pole `pid`) jest pozostałością po zabitym Kodi i zostaje usunięty od razu, bez czekania na TTL; to samo dotyczy pliku na NAS-ie z własnym `client_id`. Świeża blokada na NAS-ie z cudzym `client_id` nie jest nigdy usuwana ani przy nieudanej próbie zajęcia, ani przy zwalnianiu.
- **Uszkodzony plik lokalny (od 2.5.0):** lokalny plik blokady, który nie należy do trwającego nadawania (nieczytelny, `locked: false`, starszy niż TTL albo z innym `pid`), jest usuwany przy próbie zajęcia. Do 2.5.0 plik nieczytelny albo odblokowany zostawał na dobre: każde nadawanie kończyło się komunikatem „inna operacja jest w toku”, a usługa, nie widząc zajętej blokady, zbierała bibliotekę od nowa w każdym cyklu.
- **Wycofywanie pod blokadą (od 2.5.0):** `rollback_sudosync_ids` przestawia te same pliki `.nfo` co nadawanie, więc bierze tę samą blokadę (lokalną i na NAS-ie) i odmawia, gdy inne nadawanie trwa; okno ustawień informuje o tym przed pytaniem o potwierdzenie.
- **Manifest przed zmianą (od 2.5.0):** wpis cofnięcia dla pliku `.nfo` jest zapisywany, zanim plik zostanie zmieniony (`state: pending`, po zmianie `done`). Do 2.5.0 wpis powstawał po zmianie, więc Kodi zatrzymane w międzyczasie zostawiało plik z nowym ID bez wpisu do wycofania. Istniejący `.nfo.bak` (użytkownika albo starszej operacji) nie jest nadpisywany: kopia dostaje nazwę `.assign-<data>.bak`.
- `is_assign_ids_lock_busy` (od 2.3.2): odczyt bez zapisu; nadawanie po skanowaniu przy zajętej blokadzie nie czyta biblioteki i nie otwiera okna, tylko ponawia później.
- Odświeżanie znacznika czasu następuje po przetworzeniu każdej pozycji w bibliotece.
- Wywołania równoległe w tle bezpiecznie rezygnują z pracy, a wywołania z GUI informują użytkownika o trwającej operacji (od 2.3.0 także wtedy, gdy blokadę trzyma nadawanie po skanowaniu).
- Nadawanie po skanowaniu (od 2.3.0): najpierw ciche sprawdzenie (`preview_sudosync_ids`, bez zmian w bibliotece); gdy któryś plik `.nfo` dostaje nowe ID, nadawanie idzie w modalnym oknie postępu z przyciskiem Anuluj, bo `VideoLibrary.Refresh*` każdej zmienionej pozycji przeładowuje listy Kodi. Od początku skanowania do końca nadawania nie ma powiadomienia o brakujących ID.

---

### 2.4. Blokada konfiguracji współdzielonej i `status.json` (od 2.5.0)
- `update_shared_config` blokuje `system/config.json` katalogiem `config.json.lockdir`. Utworzenie katalogu przez `xbmcvfs.mkdirs` nie jest wyłącznością na SMB i NFS (Kodi odpowiada `True` także dla istniejącego katalogu), więc po utworzeniu zapisywany jest token właściciela (`lock_info.json`), a po 500 ms sprawdzany: jeśli wskazuje inne Kodi, to Kodi czeka na zwolnienie. Do 2.5.0 dwa Kodi mogły jednocześnie uznać blokadę za swoją i późniejszy zapis zastępował to, co zapisało drugie. Na Windows (ścieżka UNC) utworzenie katalogu jest atomowe i nic nie czeka.
- `status.json` w profilu dodatku jest zmieniany przez usługę i przez skrypt ustawień, każdy z własnego wątku. Od 2.5.0 każdy zapis to odczyt, zmiana i zapis pod blokadą (`update_local_status`): blokada wątku oraz blokada systemowa pliku `status.json.lock`. Do 2.5.0 każdy piszący czytał cały plik i zapisywał go w całości, więc późniejszy zapis po cichu usuwał to, co drugi zapisał chwilę wcześniej (np. wynik dobowego sprawdzenia aktualizacji albo pokrycie KodiBridge ID).

## 3. Identyfikacja mediów i system SudoSync ID

### 3.1. Zasada uniwersalnej identyfikacji
W SudoSync 2.x identyfikacja nie ogranicza się do pozycji posiadających zewnętrzne identyfikatory z internetowych baz danych (IMDb, TMDb, TVDb, Trakt). W celu zapewnienia niezawodnej synchronizacji filmów domowych, nagrań prywatnych oraz pozycji z niepełnymi metadanymi, wdrożono uniwersalny system **SudoSync ID**:
- Wszystkie pozycje wideo w bibliotece (filmy, odcinki seriali, teledyski) otrzymują unikalny, równoległy identyfikator: losowy UUID w wersji 4 zapisany małymi literami (np. `3f9c2a7e-5b1d-4e8a-9c0f-7d2e1b6a4c90`).
- Wstrzykiwanie do plików `.nfo`: Znacznik `<uniqueid type="kodibridge" default="...">` jest trwale zapisywany w pliku `.nfo` danego wideo (lub tworzony jest minimalny `.nfo` w razie jego braku).
- **Stary znacznik:** Do wersji 2.2.11 identyfikator miał postać `{prefix}-{num:06d}` w `<uniqueid type="sudosync">`. Od 2.2.12 ten typ jest pomijany przy odczycie `.nfo` i bazy Kodi. Wewnątrz dodatku i w migawkach na NAS identyfikator nadal ma rodzaj `sudosync`; mapowanie `kodibridge` → `sudosync` wykonują `internal_id_kind` i `internal_ids_from_external` w `sudosync_v2/identity.py`.
- **Zasada nieingerencji w istniejące ID:** Jedynym wyjątkiem od nadania nowego identyfikatora są pozycje posiadające już niepusty identyfikator typu `kodibridge` w Kodi lub w pliku `.nfo`. Zapobiega to nadpisywaniu już ustalonych tożsamości.
- **Zachowanie atrybutu domyślnego:** Jeśli plik `.nfo` posiadał już znacznik domyślny (`default="true"`), wstrzykiwany tag otrzymuje `default="false"`. Gdy plik nie posiadał żadnego taga z atrybutem domyślnym, nowy identyfikator otrzymuje `default="true"`.

### 3.2. Nadawanie ID bez wspólnego licznika
- Każde Kodi nadaje UUID samodzielnie (`new_kodibridge_id`); wspólny licznik `sudosync_id_last_number` z wersji do 2.2.11 nie jest już używany przy nadawaniu ani naprawie.
- Blokada `system/assign_ids.lock` na NAS nadal szereguje przypisywanie, żeby dwa Kodi nie zapisywały jednocześnie tych samych plików `.nfo`.
- Duplikat może powstać tylko przez skopiowanie `.nfo` razem z plikiem wideo; naprawa nadaje wtedy nowy UUID.

### 3.2b. Tryb pracy: z KodiBridge ID albo bez (od 2.3.3)
Opcja sieciowa `sudosync_id_enabled` wybiera tryb; usługa czyta ją w każdym cyklu, więc przełączenie działa także po pierwszym uruchomieniu (`SudoSyncMonitor._note_id_mode` wymusza cykl od razu).
- **Z KodiBridge ID** (`sudosync_only`): dopasowanie między urządzeniami wyłącznie po KodiBridge ID; pokrycie i komunikaty dotyczą KodiBridge ID.
- **Bez KodiBridge ID** (`external_only`): silnik widzi tylko pozycje z własnym identyfikatorem zewnętrznym (`snapshot.split_external_items`, `SyncEngine._library_view`). KodiBridge ID jest usuwany z identyfikatorów pozycji, pozycje bez identyfikatora zewnętrznego są pomijane, a pozycje dzielące identyfikator zewnętrzny w jednej bibliotece nie wchodzą do snapshotu (dotąd zatrzymywały cały snapshot błędem). Dopasowanie po `EXTERNAL_KINDS`. Pokrycie liczy `external_id_coverage` (`mode: external`): brak KodiBridge ID nie jest problemem, pozycje pominięte są tylko policzone w oknie statusu, pozycje ze wspólnym identyfikatorem są zgłaszane. Nadawanie i naprawa ID są wyłączone.
- **Przełączenie:** rekord poprzedniego snapshotu jest odnajdywany po wspólnym identyfikatorze, więc historia pól pozycji z identyfikatorem zewnętrznym zostaje. Pozycje pominięte w trybie bez KodiBridge ID wracają po włączeniu opcji jako nowe (wersja 0): stan obejrzany na jednym Kodi przechodzi na pozostałe, a różne niepuste stany trafiają do zwykłego rozstrzygania konfliktów.
- Grupowanie kopii (3.2a) działa przed tym filtrem także w trybie bez KodiBridge ID: kopie z tym samym KodiBridge ID są jedną pozycją.

### 3.2c. Wymiana KodiBridge ID poza naprawą duplikatów
`build_snapshot` łączy bieżącą pozycję z rekordem poprzedniego snapshotu po wszystkich typowanych identyfikatorach. Różny KodiBridge ID przy zgodnych pozostałych był dotąd przyjmowany tylko z mapą `renumbered_ids` (naprawa duplikatów); w każdym innym wypadku `SnapshotBuildError` zatrzymywał cały cykl LIVE i zapis stanu odtwarzania. Typowa przyczyna: inny program nadpisał `.nfo` bez znacznika `kodibridge`, a wtyczka nadała nowy UUID.
- `_is_replaced_id` przyjmuje wymianę i zachowuje wersje pól, gdy: pozycja pasuje do dokładnie jednego rekordu poprzedniego snapshotu, różnica dotyczy wyłącznie KodiBridge ID, nowego ID (bez kwalifikatora odcinka) nie było w poprzednim snapshocie, starego nie używa żadna bieżąca pozycja tego typu, a kwalifikatory `:sNNeNN` są zgodne lub jednego brak.
- Jeden rekord poprzedniego snapshotu może przejąć tylko jedna pozycja (`replaced_priors`); druga taka pozycja nadal kończy się konfliktem.
- Okno o wstrzymanej synchronizacji: `service._report_sync_failure` (wyjątek w cyklu LIVE i przy publikacji w trakcie odtwarzania) pokazuje `Dialog().textviewer(SYNC_FAILURE_TITLE, sync_failure_message(kodi_log_path(), cause, log_copy))` – ścieżka z `special://logpath`; tuż przed oknem `save_log_copy()` kopiuje `special://logpath/kodi.log` przez `xbmcvfs.copy` do `<base_path>/logs/kodi-<nazwa urządzenia>-<RRRRMMDD-GGMMSS>.log` (druga próba adresem bez danych logowania), zostawia 10 najnowszych kopii danego urządzenia, w oknie pokazuje ścieżkę bez danych logowania albo informację o niepowodzeniu; błędy kopiowania nigdy nie przerywają pracy (Android nie pozwala innym programom czytać kodi.log), adres zgłoszeń autora z ostrzeżeniem o publicznych zgłoszeniach. Znane przyczyny z naprawą we wtyczce: `SnapshotBuildError(cause=…)` → `service.sync_failure_cause` (łańcuch `__cause__`/`__context__`) → `KNOWN_SYNC_FAILURE_CAUSES` (dziś `shared_external_without_id`: pozycje bez KodiBridge ID ze wspólnym identyfikatorem zewnętrznym → „Przypisz KodiBridge ID…”). Raz na klucz przyczyny do najbliższego cyklu `committed`/`no_changes` (`_clear_sync_failure`), nie podczas odtwarzania.
- Inne Kodi mają w swoich snapshotach stary ID; dopasowanie po KodiBridge ID wznawia się, gdy każde z nich opublikuje snapshot z nowym ID odczytanym z tego samego `.nfo`.

### 3.2a. Kopie jednego wideo (2.2.14)
- Pliki z tym samym KodiBridge ID, wspólnym identyfikatorem zewnętrznym i bez sprzecznego to kopie jednego wideo (`sudosync_v2/copies.py`: `same_video`, `find_copy_groups`). Identyczny `.nfo` oznacza ten sam materiał, także przy odcinkach.
- Od 2.2.16 wpisy jednego pliku pod różną pisownią ścieżki należą do grupy kopii razem z nim (`only_repeated_spellings`); plik wieloodcinkowy nadal nie jest kopią.
- Identyfikatory z `.nfo` mają pierwszeństwo przed bazą Kodi także w naprawie duplikatów (`sudosync_core._record`, od 2.2.16), tak jak w silniku v2.
- `CopyAwareKodiAdapter` owija `KodiJsonRpcAdapter`: silnik widzi pierwszą kopię (według ścieżki) ze stanem scalonym ze wszystkich kopii; zapis do niej trafia do wszystkich kopii; `align_copies` (po cyklu synchronizacji, nie w trakcie odtwarzania) wyrównuje kopie zmienione lokalnie. Scalanie pól: kopia zmieniona od ostatniego odczytu wygrywa, przy pierwszym odczycie wartość bogatsza.
- Naprawa duplikatów (`find_duplicate_sudosync_id_groups`) pomija takie grupy.

### 3.3. Przejście z `.SudoSync` na `.KodiBridge` (2.2.12)
- Przy starcie bootstrap zamienia ścieżkę kończącą się na `.SudoSync` na sąsiedni folder `.KodiBridge` (`kodibridge_shared_path`).
- `migrate_legacy_shared_folder` przenosi tylko ustawienia sieciowe z `SudoSync.cfg` (bez licznika), ustawia `min_addon_version` nowej wersji w obu folderach, a lokalny licznik zeruje. Migawki i transakcje zostają w starym folderze, bo odnoszą się do starych ID.
- Lokalna pamięć identyfikatorów `.nfo` (`nfo_id_cache.json`) ma wersję 2; starsza jest odrzucana. Raporty przypisania i naprawy bez `"id_scheme": "kodibridge-uuid"` nie są używane do wycofania ani do zasilenia pamięci.

---

## 4. Separacja konfiguracji i mechanizmy aktualizacji

### 4.1. Separacja konfiguracji sieciowej od lokalnej
- **Konfiguracja sieciowa (`SudoSync.cfg` / `system/config.json`):** Przechowuje parametry wspólne dla całej sieci lokalnej: włączenie KodiBridge ID, wersję schematu oraz wymaganą minimalną wersję dodatku (`min_addon_version`).
- **Konfiguracja lokalna klienta (`settings.xml` w profilu dodatku):** Przechowuje unikalny UUID klienta, lokalną przyjazną nazwę (alias wyświetlany w UI), lokalną ścieżkę do udziału oraz częstotliwość sprawdzania aktualizacji (`check_updates`). Przełącznik powiadomień o danych odebranych z innego Kodi usunięto w 2.5.0: opisywane przez niego powiadomienie zniknęło już w 2.4.3. Ustawienia lokalne nigdy nie są współdzielone ani nadpisywane przez inne urządzenia.

### 4.2. Bezpieczny mechanizm aktualizacji
Wycofano przestarzały mechanizm aktualizacji z niesprawdzonych plików wrzucanych do folderu NAS. Wdrożono nowoczesny, bezpieczny proces dwutorowy:
1. **GitHub Releases API:** Usługa sprawdza dostępność nowych oficjalnych wydań (`BreakTechEu/KodiBridge-by-Sudoizm`) raz na dobę kalendarzową, przy pierwszym uruchomieniu Kodi danego dnia (lub na żądanie z poziomu ustawień). Wtyczka nigdy nie dokonuje cichej aktualizacji w tle — każdorazowo wymaga jawnej akceptacji użytkownika w oknie dialogowym.
2. **Aktualizacja z lokalnego pliku ZIP:** Użytkownik może w ustawieniach wskazać paczkę `service.sudosync-X.X.X.zip` z dysku lokalnego lub udziału sieciowego.
3. **Walidacja integralności paczki:** Przed podmianą plików każda paczka ZIP przechodzi rygorystyczną walidację (`_validate_addon_zip_package`): badana jest integralność archiwum, kanoniczna struktura katalogów wtyczki Kodi, poprawność manifestu `addon.xml` i monotoniczność numeru wersji, a od 2.5.0 także składnia każdego pliku `.py` w Pythonie tego Kodi (do 2.5.0 dało się zainstalować paczkę, po której dodatek nie startował).
4. **Atomowa podmiana z kopią bezpieczeństwa:** Instalacja odbywa się poprzez rozpakowanie do katalogu tymczasowego, utworzenie kopii zapasowej dotychczasowej wtyczki i atomową podmianę katalogów. Od 2.5.0 kopia poprzedniej wersji (`service.sudosync.__sudosync_backup__`, z `addon.xml` przemianowanym na `addon.xml.previous`, żeby Kodi nie widziało drugiej kopii dodatku) zostaje do pierwszego udanego startu nowej wersji; gdyby nowa wersja nie wystartowała, można wrócić do poprzedniej ręcznie (README, „Aktualizacja wtyczki”). Do 2.5.0 kopia była usuwana zaraz po podmianie.
5. **Strażnik minimalnej wersji sieciowej (`min_addon_version`):** Pierwszy udany start nowej wersji na danym Kodi podnosi parametr `min_addon_version` w `SudoSync.cfg` (`enforce_network_version_guard`). Od 2.5.0 nie dzieje się to już przy samej instalacji: dopóki zaktualizowane Kodi nie uruchomiło nowej wersji, pozostałe urządzenia nie dostają prośby o aktualizację, więc uszkodzone wydanie nie rozchodzi się samo po sieci. Starsze instancje Kodi przy próbie synchronizacji lub odświeżenia dzierżawy wykrywają niezgodność i wstrzymują pracę do czasu ich zaktualizowania.

---

## 5. Model danych i synchronizacja LIVE

- **Brak bezpośredniego I/O na bazach SQLite:** Całość komunikacji z Kodi odbywa się wyłącznie poprzez oficjalne JSON-RPC API (`VideoLibrary.SetMovieDetails`, `VideoLibrary.SetEpisodeDetails`).
- **Niezależne wersjonowanie atrybutów:** Każde synchronizowane pole (`playcount`, `lastplayed`, `resume`, `userrating`) posiada własny zegar logiczny Lamporta (`lc`) oraz licznik sekwencji klienta (`seq`).
- **Rozstrzyganie konfliktów (LWW per-field):** Konflikty rozstrzygane są na poziomie pojedynczych pól na korzyść wyższego zegara Lamporta, eliminując problem rozbieżności zegarów czasu rzeczywistego (RTC) urządzeń.
- **Ochrona przed pętlami zwrotnymi (Feedback-loop guard):** Zapis zmian do lokalnego Kodi rejestruje wersje docelowe (`target_versions`), dzięki czemu kolejny lokalny snapshot nie traktuje zaaplikowanych zdalnych zmian jako nowych modyfikacji lokalnych.
- **Kwarantanna skanowania biblioteki:** Nowo zaindeksowane pozycje oraz importy metadanych NFO otrzymują wersję zerową (`lc=0, seq=0`) oraz flagę `suppress_local_changes`, chroniąc istniejący na NAS stan odtworzenia przed przypadkowym nadpisaniem.
- **Zmiana biblioteki w trakcie odczytu (od 2.5.0):** gdy stronicowanie `VideoLibrary.GetMovies`/`GetEpisodes` zwraca ten sam rekord drugi raz, odczyt jest odrzucany (`LibraryChangedError`), tak jak przy zmianie liczby rekordów; do 2.5.0 wykrywano tylko zmianę sumy.
- **Niezgodne numery IMDb (od 2.5.0):** gdy Kodi zwraca różne wartości w `uniqueid.imdb` i `imdbnumber` (np. po zmianie scrapera), wygrywa `uniqueid`, a `imdbnumber` znika z rekordu. Do 2.5.0 adapter zostawiał obie wartości i jeden taki rekord zatrzymywał snapshot całej biblioteki.
- **Nazwanie rekordu:** błąd nieczytelnej pozycji (stan albo identyfikatory) podaje typ, Kodi ID i tytuł pozycji, nigdy ścieżkę z danymi logowania.
- **Ochrona podczas aktywnego odtwarzania:** W trakcie trwania seansu wtyczka wstrzymuje zdalne zapisy i synchronizację pozycji, aby nie zakłócać płynności odtwarzania.
