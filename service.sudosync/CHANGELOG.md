KodiBridge by Sudoizm 2.5.0
===========================

Poprawki po audycie kodu:

- Duże biblioteki: limit jednego pliku JSON na NAS-ie zależy od liczby pozycji (4 KiB na pozycję, co najmniej 8 MiB). Dotąd był stały 8 MiB, więc powyżej około 8 900 filmów i odcinków snapshot nie dawał się opublikować ani zapisać jako kopia przed synchronizacją.
- Mniejszy ruch na NAS-ie przy dużych synchronizacjach: dziennik transakcji powyżej 64 pozycji nie jest przepisywany w całości po każdej pozycji (przy 300 pozycjach było to 148 MiB zapisu i 442 MiB odczytu), tylko gdy zmienia się stan którejś z nich, a postęp pojedynczych pozycji trafia do małych plików obok dziennika. Zgubiony plik postępu oznacza jedynie ponowne sprawdzenie tych pozycji w Kodi.
- Pliki starych transakcji (kopie i dzienniki) są usuwane z folderu `.KodiBridge/transactions` po 7 dniach. Dotąd zostawały na zawsze, a każda synchronizacja ze zmianami zostawiała kopię całego snapshotu.
- Awaria folderu współdzielonego: gdy odświeżanie dzierżawy nie udaje się dłużej niż TTL, usługa nie kończy się do restartu Kodi, tylko pokazuje jedno powiadomienie, co 30 s sprawdza folder i po jego powrocie sama odzyskuje dzierżawę i wraca do synchronizacji. Dotąd kończyła się po trzech minutach.
- Dzierżawa aktywnego Kodi: podczas pracy liczy się właściciel zapisany w dzierżawie, a nie jej wiek, więc rozjechane zegary urządzeń nie oddają jej drugiemu Kodi. W czasie długich kroków (duża transakcja, okno postępu, publikacja snapshotu) dzierżawę odświeża wątek w tle, a jej utrata przerywa cykl bez okna błędu.
- Odzyskanie przerwanej transakcji: wartości zapisane z innych Kodi zachowują ich wersje, więc nie są ogłaszane jako zmiana z tego Kodi i nie cofają nowszych zmian z innych urządzeń. Publikacja w trakcie odtwarzania czeka, dopóki własna transakcja nie zostanie odzyskana.
- Jeden film albo odcinek o różnych numerach IMDb w `uniqueid` i w `imdbnumber` (np. po zmianie scrapera) nie zatrzymuje już całej biblioteki: wygrywa `uniqueid`. Błąd nieczytelnej pozycji podaje jej typ, Kodi ID i tytuł.
- Odczyt biblioteki, w trakcie którego Kodi zwróci ten sam rekord drugi raz, nie trafia do snapshotu: cykl jest przekładany i biblioteka jest czytana ponownie, tak jak gdy zmieni się w trakcie czytania.
- Nadawanie KodiBridge ID: wpis do wycofania jest zapisywany przed zmianą pliku `.nfo`, a istniejący `.nfo.bak` nie jest nadpisywany (nowa kopia dostaje datę w nazwie). Wycofywanie trzyma tę samą blokadę co nadawanie, a uszkodzony albo pozostały po zerwaniu plik `assign_ids.lock` nie blokuje już nadawania.
- Aktualizator: każdy plik `.py` z paczki jest sprawdzany w Pythonie tego Kodi przed instalacją, poprzednia wersja dodatku zostaje na dysku do pierwszego startu nowej, a `min_addon_version` jest podnoszony przy pierwszym starcie nowej wersji, a nie w chwili instalacji.
- Blokada `system/config.json` na SMB i NFS: dwa Kodi nie mogą już jednocześnie uznać jej za swoją. `status.json` jest zapisywany pod blokadą, więc usługa i skrypt ustawień nie nadpisują swoich zapisów.
- Okna błędów aktualizatora i testu zapisu nie pokazują już danych logowania ze ścieżki udziału.
- Usunięto przełącznik „Pokazuj powiadomienia o danych odebranych z innego Kodi”, który nic nie robił od 2.2.0 (wtedy zniknęło opisywane przez niego powiadomienie), oraz kod licznika ID z czasów silnika 1.x, od 2.4.10 bez żadnego wywołania.
- Pakiet wydania buduje `tools/build_release_zip.py` z commita git, a test pakietu pilnuje układu paczki w CI. Pliki tekstowe w paczce mają końce linii LF (w 2.4.10 były CRLF, bo paczkę zbudowano z katalogu roboczego Windows).

KodiBridge by Sudoizm 2.4.10
============================

Poprawki i optymalizacje:

- Wznowienie i wycofywanie przerwanej transakcji v2: odzyskiwanie akceptuje już dziennik w stanie „rolled_back”, a wycofanie po przerwaniu operacji („OperationAborted”) przywraca wyłącznie zmienione w niej pola zamiast nadpisywać inne.
- Bezpieczne operacje na plikach `.nfo` i konfiguracji dla udziałów Windows UNC (`\\serwer\udział`): przywracanie, wycofywanie, naprawa duplikatów i nadawanie KodiBridge ID korzystają ze spójnej warstwy VFS (z automatycznym pominięciem danych logowania w URL-ach `smb://...` w razie potrzeby), utworzenie kopii zapasowej nie nadpisuje już istniejącego `.nfo`, gdy zmiana nazwy kopii się nie powiedzie, tworzenie współdzielonego pliku `system/config.json` fail-closed nie nadpisuje już istniejącej konfiguracji po błędzie odczytu, a tworzenie blokad na UNC używa atomowego `os.mkdir`.
- Czytanie plików `.nfo` z zachowaniem UTF-8 BOM oraz bezpieczny zapis JSON podczas startu wtyczki (ponawianie `rename` przy chwilowym zablokowaniu pliku na Windows/NAS, zapis z użyciem procesu/UUID i dokładniejsza ochrona przy nieczytelnym `active_kodi_lock.json`).
- Wzmocnienie strażnika jednej aktywnej sesji Kodi: utrata dzierżawy podczas nadawania KodiBridge ID po skanowaniu albo podczas rozwiązywania konfliktów od razu zatrzymuje dalszą synchronizację, a zapis ustawień sieciowych po stronie `onSettingsChanged` odbywa się tylko przy aktywnej dzierżawie.
- Mniejszy ruch I/O w sieci i na NAS: usunięto zbędne ponowne ładowanie lokalnego snapshotu w `runtime.py`, zbędne wywołania licznika ID przy budowaniu statusu, ograniczono odświeżanie blokady `assign_ids.lock` w dużych bibliotekach do co 60 sekund, wybiórczo unieważniana jest pamięć podręczna `.nfo` dla zmienionych plików po skanowaniu oraz prawidłowo ogłaszana jest zmiana epochy KodiBridge ID po nadaniu nowych ID (także z `default.py` i przy wykorzystaniu zebranej listy pozycji).
- Poprawki interfejsu i tłumaczeń: serializacja zamykania okna postępu, brak zbędnych komunikatów przy „Rozwiąż konflikty”, poprawny odczyt wersji w `default.py` oraz kompletne polskie i angielskie komunikaty raportów i ścieżek seriali/sezonów (usunięte resztki nieprzetłumaczonych napisów).

KodiBridge by Sudoizm 2.4.9
===========================

Poprawka:

- Synchronizacja nie staje już z błędem „current episode item has conflicting identifiers with its previous snapshot: sudosync”, gdy plik z nowym KodiBridge ID ma te same identyfikatory zewnętrzne co kilka zapisanych wcześniej pozycji (np. kilka plików jednego odcinka albo odcinek w częściach). Gdy z tych pozycji w bibliotece brakuje tylko jednej, plik przejmuje jej historię. Gdy nie da się tego rozstrzygnąć, plik jest nową pozycją i przyjmuje stan z innych Kodi. Dotąd wtyczka brała pierwszą z zapisanych pozycji i wstrzymywała synchronizację.

KodiBridge by Sudoizm 2.4.8
===========================

Poprawka:

- Po skanowaniu biblioteki pliki `.nfo` są czytane z NAS tylko raz. Dotąd sprawdzanie pozycji po skanowaniu i pierwsza synchronizacja czytały je osobno, każde od nowa. Teraz sprawdzanie korzysta z identyfikatorów odczytanych raz i samo czyta tylko pliki `.nfo` bez identyfikatorów, a synchronizacja zaczyna od zapamiętanych wartości. Praca po skanowaniu skraca się o czas jednego pełnego odczytu `.nfo` (przy dużej bibliotece na NAS – o minutę lub dwie). Gdy wspólny odczyt się nie uda, sprawdzanie czyta pliki samo, jak dotąd.

KodiBridge by Sudoizm 2.4.7
===========================

Poprawki:

- Synchronizacja nie biegnie już w trakcie skanowania biblioteki. Cykl, który ruszył tuż przed skanowaniem (np. przed skanowaniem przy starcie Kodi), przerywa się, gdy Kodi zaczyna skanować, i rusza ponownie po skanowaniu i nadaniu KodiBridge ID. Nie jest to błąd i nie pokazuje okna.
- Wtyczka czeka także na koniec czyszczenia biblioteki, które Kodi robi zaraz po skanowaniu. Dotąd śledziła tylko jego koniec.
- Po skanowaniu pliki `.nfo` są czytane z NAS od nowa tylko raz. Dotąd każdy cykl do uspokojenia biblioteki czytał je wszystkie ponownie, co przy dużej bibliotece dokładało kilka minut pracy.
- Zamknięcie Kodi w trakcie synchronizacji nie zapisuje już w dzienniku błędu „non-ok status 'aborted'”. Krok przerwany w ten sposób albo przez skanowanie jest w dzienniku oznaczony jako „stopped”.

KodiBridge by Sudoizm 2.4.6
===========================

Poprawki:

- Pasek postępu w rogu ekranu nie stoi już na 0%. Po skanowaniu, podczas synchronizacji i zapisu snapshotu pokazuje, ile filmów i odcinków odczytano (np. „odcinki 800/1200”), i procent całości. Przy kolejnych krokach procent obejmuje od razu filmy i odcinki.
- Dziennik Kodi podaje czas każdego kroku pracy po skanowaniu i synchronizacji („Stage '...' finished after ... s”) wraz z liczbą odczytanych pozycji. Kroki przerwane (np. zamknięciem Kodi) są oznaczone jako „stopped”.

KodiBridge by Sudoizm 2.4.5
===========================

- Dodano informacje o pracy po skanowaniu biblioteki, podczas synchronizacji i zapisu snapshotu.
- W ustawieniach można wybrać zamknięcie Kodi po zakończeniu pracy KodiBridge i anulować oczekiwanie. Integracja z przyciskiem Wyjdź w Estuary wymaga opcjonalnej zmiany skórki.

KodiBridge by Sudoizm 2.4.4
===========================

Poprawka:

- Synchronizacja nie staje już, gdy w bibliotece pojawi się drugi plik wideo, który jest już w bibliotece (te same identyfikatory IMDb/TMDb/TVDb/Trakt), i dostanie własny KodiBridge ID. Wtyczka łączyła go z zapisanym stanem pierwszego pliku i uznawała różnicę KodiBridge ID za konflikt, choć pierwszy plik nadal jest w bibliotece pod swoim ID. Teraz drugi plik jest nową pozycją, a pierwszy zachowuje swoją historię. KodiBridge ID przeniesiony na inne wideo nadal jest konfliktem.

KodiBridge by Sudoizm 2.4.3
===========================

Poprawka:

- Pierwsza synchronizacja po starcie Kodi też czeka na koniec skanowania biblioteki. W 2.4.2 czekały tylko kolejne cykle, więc gdy skanowanie przy starcie dodało nowe pozycje, pierwszy cykl trafiał na nie, zanim dostały KodiBridge ID, i pokazywał okno „BŁĄD KodiBridge – synchronizacja wstrzymana” z przyczyną „pozycje bez KodiBridge ID mają wspólny identyfikator zewnętrzny”.
- Po skanowaniu synchronizacja czeka, aż wtyczka nada KodiBridge ID nowym pozycjom. Dotąd mogła ruszyć sekundę wcześniej i zatrzymać się z tym samym błędem.

KodiBridge by Sudoizm 2.4.2
===========================

Poprawki:

- Synchronizacja nie staje już, gdy odcinek przestał dzielić KodiBridge ID z innym plikiem (np. po usunięciu drugiej kopii). Wcześniej taki odcinek miał w zapisanym stanie ID z dopiskiem sezonu i odcinka, a po zmianie ID bez dopisku. Wtyczka uznawała to za konflikt i pokazywała okno „BŁĄD KodiBridge – synchronizacja wstrzymana”. Teraz przyjmuje zmianę i zachowuje historię pól.
- Przed każdym cyklem synchronizacji wtyczka pyta Kodi, czy biblioteka jest właśnie skanowana, i czeka do końca skanowania. Dotąd wiedziała tylko o skanowaniach rozpoczętych po jej starcie, więc skanowanie przy starcie Kodi mogło trafić na odczyt biblioteki i wywołać okno błędu. Gdy biblioteka zmieni się w trakcie odczytu z innego powodu (np. przez inny dodatek), wtyczka nie pokazuje okna błędu, tylko ponawia synchronizację po kilku sekundach.
- Komunikat o konflikcie identyfikatorów w dzienniku podaje poprzednią i obecną wartość, żeby można było wskazać, którego wideo dotyczy.

KodiBridge by Sudoizm 2.4.1
===========================

Kopia dziennika przy błędzie:

- Gdy synchronizacja stanie z powodu błędu i pojawia się okno „BŁĄD KodiBridge – synchronizacja wstrzymana”, wtyczka zapisuje kopię dziennika Kodi (kodi.log) w folderze `logs` we wspólnym folderze `.KodiBridge` na serwerze NAS, a okno podaje ścieżkę do niej. Na Androidzie inne programy nie mają dostępu do miejsca, w którym Kodi trzyma dziennik, więc dotąd nie dało się go łatwo odczytać. Nazwa kopii zawiera nazwę urządzenia oraz datę i godzinę; zostaje 10 najnowszych kopii z każdego urządzenia. Gdy kopii nie da się zapisać, okno o tym mówi, a synchronizacja działa dalej jak dotąd.

KodiBridge by Sudoizm 2.4.0
===========================

Wielojęzyczność:

- Wszystkie teksty wtyczki – okna, powiadomienia, okno statusu, kreator konfiguracji, aktualizacje, nadawanie, naprawa i wycofywanie KodiBridge ID, konflikty, komunikaty błędów i raporty – są w plikach tłumaczeń. Wtyczka jest dostępna po polsku i po angielsku; język wybiera Kodi. Dotąd po angielsku były tylko ustawienia, a wszystkie okna wyłącznie po polsku.
- Przy okazji poprawiono kilka polskich tekstów, np. w oknie wyboru operacji do wycofania jest teraz „Ostatnia naprawa zdublowanych ID” zamiast błędnej formy „Ostatnie naprawę zdublowanych ID”.
- Dziennik Kodi pozostaje bez tłumaczenia.

KodiBridge by Sudoizm 2.3.5
===========================

Okno o wstrzymanej synchronizacji:

- Tytuł okna zaczyna się od słowa „BŁĄD”: „BŁĄD KodiBridge – synchronizacja wstrzymana”.
- Gdy przyczyna jest znana, a wtyczka ma narzędzie do jej usunięcia, okno podaje przyczynę i miejsce naprawy w ustawieniach wtyczki. Dotyczy to pozycji bez KodiBridge ID, które mają wspólny identyfikator zewnętrzny (naprawa: „Przypisz KodiBridge ID wszystkim pozycjom wideo w bibliotece”). Przy pozostałych błędach okno, jak dotąd, odsyła do dziennika Kodi.
- Okno ostrzega, że zgłoszenia na GitHubie są publiczne, a dziennik może zawierać ścieżki do plików, więc warto go przejrzeć przed wysłaniem.
- Treść wyświetla się w przewijanym oknie, bo nie mieściła się już w zwykłym okienku.

KodiBridge by Sudoizm 2.3.4
===========================

- Synchronizacja nie zatrzymuje się już, gdy pozycja dostała nowy KodiBridge ID poza naprawą duplikatów, np. po nadpisaniu pliku .nfo przez inny program i ponownym nadaniu ID. Dotąd taka pozycja blokowała cały cykl: zmiany stanu obejrzenia nie były zapisywane ani wysyłane do innych Kodi, a błąd było widać tylko w dzienniku. Teraz pozycja zachowuje swoją historię, jeżeli pasuje do dokładnie jednego wcześniejszego wpisu, różni się od niego tylko KodiBridge ID, a starego ID nie ma już w bibliotece. Każda inna niezgodność identyfikatorów nadal zatrzymuje cykl.
- Gdy synchronizacja stanie z powodu błędu, wtyczka pokazuje okno z informacją, że trzeba sprawdzić dziennik Kodi, z pełną ścieżką do pliku kodi.log na danym urządzeniu. Okno podpowiada też, że analizę dziennika można zlecić swojej SI albo przesłać dziennik autorowi wtyczki (zgłoszenie na GitHubie). Pojawia się raz, do najbliższej udanej synchronizacji albo restartu Kodi, i nigdy w trakcie odtwarzania. Dotąd błąd było widać tylko w dzienniku i w oknie statusu.

KodiBridge by Sudoizm 2.3.3
===========================

Opcja KodiBridge ID przełącza tryb pracy wtyczki:

- Przy wyłączonej opcji wtyczka pracuje bez KodiBridge ID: dopasowuje pozycje między Kodi wyłącznie po identyfikatorach IMDb/TMDb/TVDb/Trakt i nie używa KodiBridge ID zapisanych wcześniej w plikach .nfo. Dotąd w tym trybie nadal dopasowywała pozycje po KodiBridge ID, jeśli były w plikach.
- W trybie bez KodiBridge ID znikają komunikaty o brakujących i zdublowanych KodiBridge ID (powiadomienie przy starcie, okno statusu, dziennik). Okno statusu pokazuje, ile pozycji jest synchronizowanych.
- Pozycje bez identyfikatora zewnętrznego są w tym trybie pomijane; okno statusu podaje tylko ich liczbę.
- Pozycje dzielące jeden identyfikator zewnętrzny (np. dwie wersje filmu) nie są w tym trybie synchronizowane i są wskazane w oknie statusu. Dotąd taka para zatrzymywała całą synchronizację.
- Opcję można przełączyć w każdej chwili: tryb zmienia się od razu, bez restartu Kodi. Po ponownym włączeniu opcji pozycje wcześniej pomijane wracają do synchronizacji; gdy w międzyczasie ta sama pozycja została obejrzana na dwóch Kodi z różnym stanem, wtyczka pyta, który stan zostawić.

KodiBridge by Sudoizm 2.3.2
===========================

Poprawki po przeglądzie kodu 2.3.1:

- Nadawanie KodiBridge ID: gdy blokadę nadawania na NAS-ie trzyma inne Kodi, nieudana próba jej zajęcia nie usuwa już cudzego pliku blokady (dotąd druga próba przechodziła). Przy zwalnianiu blokady usuwany jest tylko własny plik.
- Blokada nadawania pozostawiona przez Kodi zabite w trakcie nadawania ID (np. przez Androida) nie wstrzymuje już nadawania na 30 minut. Wtyczka rozpoznaje, że blokadę zapisał proces Kodi, który już nie działa, i ją usuwa.
- Nadawanie po skanowaniu biblioteki, gdy trwa inne nadawanie (np. ręczne): wtyczka czeka bez czytania biblioteki i bez otwierania okna postępu. Dotąd co kilkanaście sekund czytała od nowa pliki .nfo, a okno postępu mogło się na chwilę pojawiać.
- Strażnik pojedynczego Kodi: podczas nadawania KodiBridge ID po skanowaniu wtyczka odświeża swoją blokadę aktywnego Kodi co 60 s. Dotąd przy nadawaniu dłuższym niż 3 minuty blokada wygasała i drugie Kodi mogło wystartować. Gdy w tym czasie blokadę przejmie inne Kodi, nadawanie zostaje przerwane.
- Przy wyłączonej opcji KodiBridge ID skanowanie biblioteki nie wycisza już do restartu Kodi powiadomienia o problemach w bibliotece.
- Plik .nfo jest zamykany także wtedy, gdy jego odczyt się nie powiedzie; to samo dotyczy pliku próbnego w teście zapisu folderu wspólnego.

KodiBridge by Sudoizm 2.3.1
===========================

Poprawka trwałej blokady synchronizacji po przerwanej operacji:

- Naprawa trwałej blokady synchronizacji: jeśli Kodi zostało przerwane w trakcie synchronizacji, a potem z jego biblioteki zniknęła któraś z synchronizowanych pozycji (np. po czyszczeniu biblioteki), dokończenie przerwanej operacji kończyło się błędem „VideoLibrary.GetMovieDetails failed (-32602): Invalid params” przy każdym starcie. Znacznik operacji zostawał na NAS-ie i wstrzymywał synchronizację na wszystkich Kodi. Teraz taka pozycja jest pomijana bez zapisu, a operacja zostaje dokończona.
- Gdy synchronizację wstrzymuje niedokończona operacja innego Kodi (np. Kodi zamknięte przez Androida w trakcie synchronizacji), wtyczka pokazuje okno z nazwą tamtego urządzenia, czasem rozpoczęcia operacji i prośbą o uruchomienie na nim Kodi i zamknięcie go z menu Kodi. Dotąd informacja trafiała tylko do dziennika Kodi, a synchronizacja stała bez słowa. Okno pojawia się raz na uruchomienie Kodi, nie w trakcie odtwarzania. Cudza operacja nadal nie jest przejmowana.

KodiBridge by Sudoizm 2.3.0
===========================

Komunikaty wtyczki – tylko o problemach i tylko tam, gdzie trzeba szukać:

- Okno statusu przy każdym problemie z KodiBridge ID (bez ID, zdublowane ID, wspólne ID zewnętrzne, ten sam plik dwa razy w bibliotece) podaje tylko, gdzie szukać: film albo serial i sezon. Bez ścieżek i bez porad naprawy (dotychczasowa rada „usuń zbędny wpis (np. drugi serial)” bywała myląca, gdy serial był w bibliotece raz, a dwa razy tylko jego odcinki). To samo w oknie „Napraw zdublowane KodiBridge ID”. Ścieżki zostają w dzienniku Kodi.
- Gdy nie ma problemów, wtyczka się nie odzywa: zniknęło powiadomienie „KodiBridge LIVE – Zsynchronizowano zmian z sieci”.
- Powiadomienie o pozycjach bez KodiBridge ID nie pojawia się w trakcie skanowania biblioteki i nadawania ID po nim, tylko gdy po nadaniu czegoś nadal brakuje.
- Nadawanie KodiBridge ID po skanowaniu biblioteki pokazuje to samo okno postępu co nadawanie ręczne (z przyciskiem Anuluj), gdy któryś plik .nfo dostaje nowe ID. Dotąd działo się to bez okna, a odświeżanie każdej zmienionej pozycji powodowało miganie i przeskakiwanie list w Kodi. Gdy nic nie trzeba nadawać, nadal nic nie widać.
- Ręczne nadawanie KodiBridge ID uruchomione w trakcie innego (np. po skanowaniu) mówi, że nadawanie już trwa. Dotąd okno wyszukiwania zamykało się bez słowa.

KodiBridge by Sudoizm 2.2.16
============================

Poprawki po audycie zewnętrznym 2.2.14–2.2.15 (Gemini/Argon i ChatGPT):

- Kopie jednego wideo: ocena nadana kopii, która wcześniej nie miała oceny, nie ginie już przy wyrównaniu kopii (dotąd wracała do zera). Usunięcie oceny też jest zachowywane.
- Ten sam plik w bibliotece pod dwiema pisowniami ścieżki (np. różna wielkość liter) razem z kopią na innym dysku to jedna grupa kopii. Synchronizacja traktuje je jak jedną pozycję, a „Napraw zdublowane KodiBridge ID” nie nadaje już kopii nowego ID. Plik wieloodcinkowy nadal nie jest kopią.
- „Napraw zdublowane KodiBridge ID” bierze identyfikatory IMDb/TMDb/TVDB/Trakt najpierw z pliku .nfo, a dopiero potem z bazy Kodi, tak jak synchronizacja.
- Strażnik pojedynczego Kodi liczy wiek blokady według zegara NAS-a (czas pliku blokady wobec czasu krótko zapisanego pliku próbnego), więc różnice zegarów urządzeń nie przepuszczają drugiego Kodi ani nie blokują startu bez końca.
- Nieczytelny albo uszkodzony plik blokady: trzy próby co 5 s, potem start zatrzymany z komunikatem (wcześniej start szedł dalej).
- Po zapisaniu blokady wtyczka sprawdza ją ponownie; z dwóch Kodi uruchomionych w tej samej chwili jedno ustępuje.
- Gdy blokady nie da się odświeżyć dłużej niż 3 minuty (np. NAS nie odpowiada), usługa się zatrzymuje.
- Zmiana folderu wspólnego w konfiguratorze: stara blokada jest zwalniana, a nowa ścieżka zapisywana dopiero po sprawdzeniu, czy inne Kodi nie pracuje.
- Nazwa urządzenia z pliku blokady jest pokazywana bez znaczników formatowania Kodi i skrócona.
- Pliki .nfo z deklaracją DOCTYPE albo ENTITY nie są parsowane (ochrona przed atakami rozrostu encji XML, niezależnie od wersji parsera w Kodi); są zgłaszane jako nieczytelne.
- Limity rozmiaru: pliki JSON czytane przy starcie (8 MB) i pakiety ZIP aktualizacji (50 MB) przed pobraniem albo skopiowaniem.
- Nadawanie KodiBridge ID: gdy podmiana pliku .nfo i przywrócenie oryginału się nie uda, błąd trafia do logu, a pliki .bak i .new zostają.
- Login bez hasła w adresie udziału jest maskowany w komunikatach błędów.

KodiBridge by Sudoizm 2.2.15
============================

- Strażnik pojedynczego Kodi sprawdza przy starcie, czy inne Kodi jest aktywne, zanim wtyczka cokolwiek zapisze w folderze wspólnym na NAS-ie. Wcześniej to sprawdzenie było na końcu startu: najpierw szedł test zapisu, ewentualne przejście z `.SudoSync`, kreator konfiguracji i kontrola wersji, która mogła zapisać `min_addon_version` w `SudoSync.cfg` albo zaproponować aktualizację, choć inne Kodi właśnie pracowało. Teraz przy aktywnym innym Kodi start kończy się oknem „inne Kodi jest aktywne” bez żadnego zapisu. Przy przejściu z `.SudoSync` sprawdzane są oba foldery.

KodiBridge by Sudoizm 2.2.14
============================

- Kopie jednego wideo: dwa różne pliki z tym samym KodiBridge ID, które mają też wspólny identyfikator zewnętrzny (IMDb/TMDb/TVDB/Trakt) i nie różnią się żadnym, nie są już zdublowanym ID. Tak bywa, gdy ten sam film leży na dysku lokalnym i na NAS-ie, a jego .nfo skopiowano razem z plikiem. Gdy identyfikatory zewnętrzne się różnią albo ich brak, to nadal zdublowane ID.
- Synchronizacja traktuje kopie jak jedną pozycję: obejrzenie, wznowienie albo ocena dowolnej kopii trafia do pozostałych kopii na tym Kodi i do innych Kodi; zmiana z innego Kodi trafia do wszystkich kopii. Gdy przy pierwszym odczycie kopie mają różny stan, wygrywa bogatszy (większy licznik, późniejsza data); później wygrywa kopia, którą zmieniono.
- „Napraw zdublowane KodiBridge ID” pomija kopie jednego wideo, a okno statusu nie liczy ich jako duplikatów.

KodiBridge by Sudoizm 2.2.13
============================

Poprawki po audycie zewnętrznym 2.2.8–2.2.12 (Gemini/Argon i ChatGPT):

- Przejście z `.SudoSync` na `.KodiBridge` zmienia ustawienie folderu dopiero po udanym teście zapisu i migracji. Wcześniej, gdy NAS przy starcie jeszcze nie odpowiadał, ustawienie było już zmienione, a migracja (przeniesienie ustawień i minimalna wersja w starym folderze) nie wykonywała się nigdy. Teraz nieudana próba jest powtarzana przy następnym starcie.
- Folder `.SudoSync` jest rozpoznawany bez względu na wielkość liter, także w kreatorze wyboru folderu. Ścieżki UNC zakończone ukośnikiem wstecznym nie dostają już mieszanego separatora `\/` przy odczycie konfiguracji.
- Gdy stary `SudoSync.cfg` jest uszkodzony albo go nie ma, nowa konfiguracja powstaje z ustawień tego Kodi zamiast kreatora przy starcie.
- Przypisywanie i naprawa KodiBridge ID nie odczytują ani nie zapisują już na NAS-ie pozostałości po wspólnym liczniku (numer sieci i ostatni numer).
- Ten sam plik w bibliotece pod ścieżkami różniącymi się danymi logowania w adresie albo zapisem `\\host\udział` i `smb://host/udział` jest traktowany jak jeden plik, tak jak przy różnej wielkości liter. Przykłady w oknie statusu i w `status.json` nie zawierają danych logowania.
- Kopia `.repair-<data>.bak` z tej samej sekundy nie jest używana drugi raz; kolejna dostaje numer.
- Pamięć identyfikatorów .nfo nie jest odtwarzana z raportu przypisania, jeśli po nim była naprawa duplikatów.
- Wycofanie rozpoznaje plik przywrócony wcześniej, gdy nie udało się zapisać postępu, i nie zgłasza go jako błędu.
- Ścieżki z elementami `.` i `..` są porządkowane przed użyciem długiej formy `\\?\UNC\`. Dłuższe łańcuchy zmian KodiBridge ID (do 64 kroków) są rozpoznawane.

KodiBridge by Sudoizm 2.2.12
============================

- Nowy znacznik KodiBridge ID w plikach .nfo: `<uniqueid type="kodibridge">` z losowym identyfikatorem UUID (np. `3f9c2a7e-5b1d-4e8a-9c0f-7d2e1b6a4c90`) zamiast kolejnych numerów `PREFIKS-000123`. Każde Kodi nadaje ID samodzielnie, bez wspólnego licznika na NAS-ie, więc nie zużywa już numerów i nie musi rezerwować ich przed zapisem. Blokada przypisywania na NAS-ie zostaje.
- Stary znacznik `<uniqueid type="sudosync">` jest pomijany w plikach .nfo i w bazie Kodi. Pozycja, która ma tylko stary numer, jest traktowana jak pozycja bez KodiBridge ID i dostanie nowe ID przy przypisywaniu.
- Folder wspólny na NAS-ie: przy pierwszym uruchomieniu wtyczka przechodzi z `.SudoSync` na nowy folder `.KodiBridge` obok niego. Przenosi ustawienia sieciowe, a stan synchronizacji zaczyna od nowa, bo stare migawki odnoszą się do starych numerów. Stan obejrzenia zostaje w bibliotece każdego Kodi i trafia do nowego folderu przy pierwszej synchronizacji. W starym folderze wtyczka ustawia minimalną wersję 2.2.12, więc Kodi ze starszą wersją dostaje prośbę o aktualizację zamiast synchronizować się osobno.
- Lokalna pamięć identyfikatorów .nfo (`nfo_id_cache.json`) ze starszej wersji jest odrzucana i budowana od nowa. „Wycofaj ostatnio przypisane ID” nie proponuje operacji sprzed 2.2.12.
- „Napraw zdublowane KodiBridge ID” nadaje nowe UUID. Okno statusu i podsumowania nie pokazują już „ostatniego numeru”, a ustawienie „Nazwa sieci (prefiks KodiBridge ID)” jest ukryte, bo nie jest już używane.

KodiBridge by Sudoizm 2.2.11
============================

- Brak pliku .nfo nie jest już liczony jako „nieczytelne .nfo”. Tak było np. dla pozycji biblioteki, której pliki zmieniły nazwę albo zniknęły od ostatniego skanowania, albo dla pozycji w ogóle bez .nfo. Brakujący plik oznacza teraz po prostu brak metadanych. Jako nieczytelne zgłaszane są tylko pliki, które istnieją, a nie dają się odczytać: puste, niepoprawny UTF-8 albo XML, za duże, z błędem dostępu. Nieaktualne wpisy biblioteki usuwa w Kodi „Wyczyść bibliotekę”.

KodiBridge by Sudoizm 2.2.10
============================

- Ten sam plik wpisany do biblioteki Kodi pod dwiema ścieżkami różniącymi się tylko wielkością liter (np. serial zeskanowany dwa razy: „My Sister Is Unusual” i „My Sister is Unusual” na udziale SMB, który nie rozróżnia wielkości liter) nie jest już liczony jako zdublowane KodiBridge ID. Okno statusu i powiadomienie pokazują go osobno jako „ten sam plik dwa razy w bibliotece” z podpowiedzią, żeby usunąć zbędny wpis z biblioteki Kodi. Kodi.log wymienia przykładowe ścieżki.
- „Napraw zdublowane KodiBridge ID” porównuje ścieżki plików bez rozróżniania wielkości liter i nie nadaje już nowego numeru drugiemu wpisowi tego samego pliku. Wcześniej nowy numer trafiał do tego samego pliku .nfo, więc duplikat zostawał, a każda naprawa zużywała kolejne numery z licznika. Podsumowanie naprawy wymienia takie wpisy osobno.

KodiBridge by Sudoizm 2.2.9
===========================

- Naprawiono „nieczytelne .nfo” dla plików o bardzo długiej ścieżce na udziale sieciowym w Windows. Ścieżka UNC dłuższa niż ok. 260 znaków (np. długa nazwa odcinka w folderach serialu o długiej nazwie) kończyła się błędem „No such file or directory”, mimo że plik istniał. Ścieżki od 240 znaków są teraz otwierane w formie rozszerzonej `\\?\UNC\…`, która nie ma tego limitu.
- Po naprawie zdublowanych ID albo wycofaniu ID stare numery nie wracają już do pamięci identyfikatorów .nfo. Wyczyszczona pamięć (`nfo_id_cache.json`) zostaje zapisana jako pusta, a nie usunięta. Wcześniej, gdy Kodi zamknięto przed ponownym odczytem biblioteki, wtyczka przy starcie odtwarzała pamięć z raportu ostatniego przypisywania ID (`assign_ids_manifest.json`), który mógł zawierać nieaktualne numery. Ten raport nie jest też używany po wycofaniu przypisania.

KodiBridge by Sudoizm 2.2.8
===========================

Poprawki po audycie zewnętrznym 2.2.7 (ChatGPT i Gemini/Argon):

- Naprawa zdublowanych ID nie usuwa już wcześniejszych kopii zapasowych. Gdy obok pliku jest już `.repair.bak`, nowa kopia dostaje nazwę `.repair-<data i godzina>.bak`.
- Wpis potrzebny do wycofania trafia do `repair_ids_manifest.json` przed zmianą pliku `.nfo`. Jeśli raportu nie da się zapisać, naprawa nie zmienia żadnego pliku i kończy się komunikatem.
- Błąd w trakcie podmiany pliku (np. zerwane połączenie SMB między dwiema zmianami nazwy) przywraca oryginalny `.nfo` z kopii. Wcześniej przy wyjątku plik mógł zostać tylko pod nazwą kopii.
- Przed podmianą plik `.nfo` jest odczytywany ponownie. Jeśli zmienił się w trakcie naprawy, zostaje nietknięty, a pozycja trafia na listę pominiętych.
- Wybór pozycji zachowującej numer opiera się wyłącznie na migawkach innych Kodi (bez własnej migawki tego urządzenia). Gdy pod jednym ID inne Kodi synchronizują różne pozycje, numer zachowuje ta, którą zna najwięcej urządzeń, a podsumowanie wyraźnie o tym ostrzega.
- Wartość KodiBridge ID w zakomentowanym fragmencie `.nfo` (`<!-- … -->`) nie jest zmieniana.
- „Wycofaj ostatnio przypisane ID” zapisuje postęp po każdym pliku. Przerwane wycofanie można uruchomić ponownie: pliki już przywrócone nie są liczone jako błędy, a dokończona operacja nie jest proponowana drugi raz. Wycofanie przywraca też plik po naprawie przerwanej między dwiema zmianami nazwy.
- Znacznik zmiany KodiBridge ID jest zapisywany lokalnie przed publikacją w `system/config.json` (i przywracany, gdy publikacja się nie uda), więc usługa tego samego Kodi nie bierze własnej zmiany za cudzą. Ponowny odczyt `.nfo` jest zlecany od razu po naprawie lub wycofaniu, a nie dopiero po zamknięciu okna z podsumowaniem.
- Przyjęcie nowego numeru w migawce działa także dla łańcucha zmian (naprawa, wycofanie, ponowna naprawa), gdy inne Kodi nie widziało kroków pośrednich. Kwalifikatory odcinków `:sNNeNN` muszą się zgadzać, jeśli oba identyfikatory je mają.
- Pokrycie KodiBridge ID liczy duplikaty według plików: różne pliki z tym samym ID to duplikat (np. skopiowany szablon `.nfo` dla kolejnego odcinka), a kilka pozycji z jednego pliku nie. Wcześniej dwa różne odcinki w osobnych plikach z jednym ID nie były zgłaszane.
- Pasek „KodiBridge — sprawdzam konflikty zmian” jest zamykany również przy zatrzymaniu usługi (zamknięcie Kodi, przejęcie sesji przez inne Kodi).

KodiBridge by Sudoizm 2.2.7
===========================

- Gdy w bibliotece tego Kodi są pozycje bez KodiBridge ID, zdublowane ID, pozycje blokujące synchronizację albo nieczytelne pliki .nfo, KodiBridge pokazuje powiadomienie w rogu ekranu, np. „Pozycje biblioteki: bez KodiBridge ID: 5, blokujące synchronizację: 2. Szczegóły w oknie statusu KodiBridge.”. Powiadomienie pojawia się przy pierwszym sprawdzeniu po uruchomieniu Kodi i ponownie, gdy liczby się zmienią; nigdy w trakcie odtwarzania filmu (wtedy po jego zatrzymaniu).
- „Rozwiąż konflikty” od razu informuje, że sprawdzanie może potrwać kilka minut, i do czasu wyniku pokazuje w rogu ekranu pasek postępu z czasem trwania („trwa N min”). Gdy synchronizacja jest chwilowo niemożliwa albo biblioteka nie jest gotowa do odczytu, pasek mówi, na co czeka. Po 15 minutach bez wyniku sprawdzanie jest przerywane z komunikatem. Wcześniej po pierwszym komunikacie nic nie było widać aż do wyniku.
- Po „Przypisz KodiBridge ID…” i „Wycofaj KodiBridge ID…” ponowny odczyt plików .nfo jest zlecany tylko wtedy, gdy któryś plik faktycznie się zmienił. Wcześniej każde uruchomienie, także bez zmian, wymuszało pełny odczyt wszystkich .nfo, co na wolnym NAS spowalniało następne sprawdzenie konfliktów.
- Nowy przycisk „Napraw zdublowane KodiBridge ID” w ustawieniach. Pozycjom biblioteki, które mają to samo KodiBridge ID, nadaje nowe numery ze wspólnego licznika (rezerwowanego przed każdą zmianą pliku). W każdej grupie numer zachowuje pozycja, którą inne Kodi już synchronizuje pod tym ID (rozpoznana po IMDb/TMDb/TVDB/Trakt w migawkach na NAS), a gdy takiej nie ma, pierwsza według ścieżki pliku. Odcinki jednego pliku wieloodcinkowego nie są traktowane jako duplikaty. Zmienione pliki `.nfo` dostają kopię `.repair.bak` (dotychczasowe `.bak` z przypisywania zostają nietknięte), raport trafia do `repair_ids_manifest.json`, a po zakończeniu widać listę zmian, pozycji, które zachowały numer, i pominiętych (np. gdy ID pochodzi tylko z bazy Kodi, a nie z pliku `.nfo`). Okno statusu przy zdublowanych ID wskazuje ten przycisk.
- „Wycofaj ostatnio przypisane ID” pozwala wybrać, czy cofnąć ostatnie przypisanie, czy ostatnią naprawę duplikatów.
- Po naprawie i po wycofaniu KodiBridge zapisuje w `system/config.json` znacznik zmiany (`nfo_id_epoch`) i listę zamienionych numerów (`kodibridge_id_renumbered`). Każde Kodi po zauważeniu nowego znacznika (najpóźniej po 30 sekundach albo przy starcie) raz odczytuje ponownie pliki `.nfo`, a pozycja z nowym numerem zachowuje historię synchronizacji zamiast blokować migawkę błędem „conflicting identifiers”. Wcześniej inne Kodi trzymały stare ID w pamięci podręcznej `nfo_id_cache.json` bez końca.

KodiBridge by Sudoizm 2.2.6
===========================

- Okno statusu pokazuje pokrycie KodiBridge ID biblioteki tego Kodi: ile filmów i odcinków ma KodiBridge ID, a jeśli coś jest nie tak, ile pozycji nie ma ID, ile ma zdublowane ID, ile ma wspólny identyfikator zewnętrzny (IMDb/TMDb/TVDB/Trakt) przy braku KodiBridge ID (to blokuje synchronizację) i ile plików .nfo nie dało się odczytać. Liczniki są liczone przy każdym odczycie biblioteki, także wtedy, gdy synchronizacja zatrzymała się z błędem, i zapisywane w `status.json` (`kodibridge_id_coverage`). W dzienniku Kodi pojawia się wpis „KodiBridge ID coverage” z przykładami konkretnych pozycji, powtarzany tylko po zmianie.

KodiBridge by Sudoizm 2.2.5
===========================

- Naprawiono przerywanie nadawania KodiBridge ID z błędem „Nie udało się zapisać licznika KodiBridge ID na NAS: [WinError 5] Odmowa dostępu … config.json.new -> config.json” (Windows, udział SMB). Usługa w tle odczytywała `system/config.json` co około 2 sekundy, a Windows odmawia podmiany pliku, który jest w tej chwili otwarty. Podmiana jest teraz ponawiana do 10 razy z rosnącą przerwą, a usługa odczytuje ten plik najwyżej raz na 30 sekund. Przerwanie nie powodowało zdublowanych numerów: licznik jest rezerwowany przed zmianą pliku .nfo.

KodiBridge by Sudoizm 2.2.4
===========================

- Poprawki po audycie zewnętrznym 2.2.3 (Gemini i ChatGPT):
  - Okno wyboru przy konflikcie nie wstrzymuje już podtrzymywania sesji aktywnego Kodi: dzierżawa w `active_kodi_lock.json` jest odświeżana w tle co 30 s, dopóki okno jest otwarte, i jeszcze raz przed zapisem. Gdy dzierżawa zostanie utracona, wybór nie jest zapisywany.
  - Wybór jest stosowany tylko do konfliktu, który użytkownik widział (ta sama pozycja i ta sama wersja). Jeśli w międzyczasie konflikt się zmienił, nic nie jest zapisywane, a pytanie wraca w następnym cyklu.
  - Błąd zapisu wyboru nie odkłada już konfliktu do ponownego uruchomienia Kodi: pojawia się komunikat, błąd trafia do okna statusu, a pytanie wraca w kolejnym cyklu (po trzech nieudanych próbach odkładane do ponownego uruchomienia). Powiadomienie końcowe podaje osobno zapisane, nieaktualne i nieudane wybory.
  - Przed każdym kolejnym oknem konfliktu sprawdzane jest także skanowanie biblioteki, nie tylko odtwarzanie.
  - Nieudana publikacja zmiany statusu lub oceny w trakcie odtwarzania jest ponawiana po 10 s; wcześniej czekała do kolejnego okresowego zapisu.
  - Błąd zapisu do dziennika Kodi nie może przerwać pracy silnika synchronizacji.
- Konflikty: jedno okno w postaci tabeli na każdą pozycję. Wiersze to pola, które się różnią (liczba odtworzeń, ostatnie odtworzenie, punkt wznowienia, ocena), kolumny to urządzenia; w każdym wierszu wybiera się wartość (można łączyć wartości z różnych urządzeń), a potem „Zapisz” albo „Później”. Domyślnie zaznaczona jest nowsza data ostatniego odtworzenia, a w pozostałych wierszach wartość z tego Kodi. Obsługa myszą, klawiaturą i pilotem; prawy przycisk myszy albo Wstecz działa jak „Później”. Wszystkie pola pozycji są zapisywane jednym przebiegiem (wcześniej osobno dla każdego pola, z długą przerwą między oknami), a w trakcie zapisu widać komunikat „Zapisuję wybór…”. Gdy tabeli nie da się wyświetlić, używane są dotychczasowe okna wyboru dla każdego pola.
- Po nadaniu albo wycofaniu KodiBridge ID z ustawień usługa od razu odczytuje identyfikatory z plików .nfo na nowo (wcześniej korzystała z zapamiętanych do najbliższego skanowania biblioteki).
- Dokumentacja: limity paczki ZIP aktualizatora w `docs/V2_DESIGN.md`.
- Testy: odzyskiwanie po awarii w trakcie pomijania jednej z kilku pozycji, konflikt dla odcinka w dwóch częściach ze wspólnym zewnętrznym ID, podtrzymanie dzierżawy podczas okna, zmiana konfliktu w trakcie wyboru, ponowienie nieudanej publikacji.

KodiBridge by Sudoizm 2.2.3
===========================

- Dziennik Kodi: komunikaty silnika v2 trafiają do kodi.log z właściwym poziomem (DEBUG, INFO, WARNING, ERROR) i prefiksem `[SudoSync] v2.<moduł>:`. Wcześniej ostrzeżenia v2 były zapisywane jako ERROR, a komunikaty INFO i DEBUG ginęły.
- Pozycje ze wspólnymi zewnętrznymi ID i różnymi KodiBridge ID (np. odcinek emitowany w kilku częściach) nie generują już w każdym cyklu osobnego komunikatu dla każdej pary. Zamiast tego jeden zbiorczy wpis INFO z liczbą takich par, powtarzany tylko po zmianie tej liczby; szczegóły na poziomie DEBUG. Zachowanie synchronizacji bez zmian.
- Zmiana statusu obejrzenia lub oceny wprowadzona podczas odtwarzania filmu jest publikowana na NAS po około 2 sekundach, bez czekania na okresowy zapis (wcześniej do `live_poll_seconds`, domyślnie 60 s). Postęp odtwarzania nadal co `live_poll_seconds`; zmiany z innych Kodi są nadal stosowane dopiero po zatrzymaniu filmu.
- Sprawdzanie aktualizacji na GitHub Releases odbywa się raz na dobę kalendarzową, przy pierwszym uruchomieniu Kodi danego dnia (albo tuż po północy, jeśli Kodi działa dalej). Wcześniej najwcześniej 24 godziny po poprzednim sprawdzeniu, przez co pora sprawdzania przesuwała się z dnia na dzień i bywała pomijana.
- Okno statusu: „Ostatnio odebrano” pokazuje liczbę zmian i czas ostatniego cyklu, który rzeczywiście odebrał zmiany z innych Kodi (wcześniej kolejny cykl bez zmian nadpisywał tę liczbę zerem). Z pliku `status.json` w profilu Kodi są usuwane nieużywane pola po silniku 1.x (np. `last_local_probe_*`).
- Rozwiązywanie konfliktów: gdy to samo pole zmieniono na dwóch Kodi bez wskazania, która zmiana jest nowsza (np. liczba odtworzeń 1 i 2), pojawia się okno wyboru z wartościami z poszczególnych urządzeń. Wybrana wartość trafia na wszystkie Kodi. Podczas odtwarzania okno czeka na zatrzymanie filmu; „Później” odkłada pytanie do następnego uruchomienia Kodi. Nowa akcja „Rozwiąż konflikty” w ustawieniach (grupa ze statusem) wywołuje sprawdzenie od razu. Wcześniej takie pole pozostawało rozbieżne bez żadnej informacji.

KodiBridge by Sudoizm 2.2.2
===========================

- Odzyskiwanie przerwanego zapisu nie blokuje już synchronizacji na stałe. Gdy stan pozycji w Kodi zmienił się od przerwania (np. po dalszym oglądaniu) albo pod tym Kodi ID jest inna pozycja, pozycja jest pomijana bez zapisu (aktualna wartość w Kodi wygrywa), oznaczana w dzienniku jako `superseded`, a sesja jest kończona. Wcześniej taki dziennik (np. z czasów równoległych silników v1/v2) blokował synchronizację z komunikatem „manual inspection is required”, bez możliwości zdjęcia blokady przez użytkownika.
- Naprawiono błąd startu usługi „local variable 'v2_startup' referenced before assignment”, gdy odzyskiwanie przy starcie zgłosiło błąd.
- Okno statusu: błąd cyklu synchronizacji jest zapisywany także przy zablokowanej sesji v2, nieoczekiwanym wyniku v2 i braku silnika v2 (wcześniej tylko przy wyjątku). Publikacja snapshotu w trakcie odtwarzania odświeża czas ostatniego snapshotu w oknie statusu (uwagi z audytu Gemini).

KodiBridge by Sudoizm 2.2.1
===========================

- Poprawki po audycie zewnętrznym 2.2.0:
  - Po zapisaniu zmian w Kodi snapshot jest aktualizowany po pełnym zestawie identyfikatorów pozycji. Wcześniej dwie pozycje ze wspólnym zewnętrznym ID (np. odcinki z jednego pliku) i różnym KodiBridge ID powodowały błąd „does not uniquely match” i brak publikacji snapshotu po udanym zapisie.
  - Strażnik wersji: anulowanie lub nieudana instalacja z pliku ZIP kończy się komunikatem o wstrzymaniu synchronizacji (wcześniej brak komunikatu).
  - Dokumentacja (`docs/ARCHITECTURE.md`, `docs/V2_DESIGN.md`) opisuje v2 jako jedyny silnik.
- Testy: regresja dla wspólnego zewnętrznego ID, ścieżki instalacji z ZIP w strażniku wersji oraz kolejności bootstrapu (strażnik wersji przed jakąkolwiek synchronizacją).

KodiBridge by Sudoizm 2.2.0
===========================

- Jeden silnik synchronizacji: usunięto silnik 1.x (cykl LIVE v1, analiza dry-run, synchronizacja początkowa v1, `sudosync_merge.py`). Usługa synchronizuje wyłącznie przez v2; stare pliki 1.x na NAS (`clients/<nazwa>--<id>.json`, `live/`, `reports/`, `backups/`) nie są czytane, zapisywane ani kasowane i można je usunąć ręcznie; wtyczka nie tworzy już katalogu `live/`. Usunięto nieużywane akcje menu skryptu (dryrun, arminitial, applyinitial, selectbase, resetbase, livesync, collect); okno statusu pokazuje dane v2.
- Dopasowanie pozycji: przy włączonej w sieci opcji KodiBridge ID planowanie synchronizacji i inicjalizacji dopasowuje pozycje wyłącznie po KodiBridge ID; IMDb/TMDb/TVDb/Trakt są używane tylko przy wyłączonej opcji.
- Strażnik wersji: gdy w trakcie odtwarzania wykryta zostanie nowsza wersja w sieci, pytanie o aktualizację pojawia się po zatrzymaniu filmu (wcześniej usługa zatrzymywała się bez pytania). Komunikaty informują, że bez aktualizacji KodiBridge nie synchronizuje tego Kodi i zapyta ponownie po następnym uruchomieniu Kodi.
- Porządki w repozytorium: usunięto nieużywany dokument `docs/TEST_NA_KODI.md`.
- CI: dwa równoległe workflowy połączono w jeden (`.github/workflows/ci.yml`: compileall dla `service.sudosync`, `tests` i `tools` oraz unittest na Pythonie 3.8, 3.10, 3.11 i 3.12, z możliwością ręcznego uruchomienia).

KodiBridge by Sudoizm 2.1.4
===========================

- Dokończenie zmiany nazwy widocznej dla użytkownika na KodiBridge by Sudoizm:
  - Teksty ustawień (`strings.po` pl/en), tytuły okien dialogowych i powiadomienia w Kodi używają nazwy KodiBridge; identyfikator SudoSync ID nazywa się w interfejsie KodiBridge ID.
  - `addon.xml`: `provider-name` zmieniony na Sudoizm.
  - Adres API aktualizacji GitHub Releases wskazuje repozytorium `BreakTechEu/KodiBridge-by-Sudoizm`.
  - Bez zmian technicznych: identyfikator dodatku `service.sudosync`, katalog `.SudoSync` i plik `SudoSync.cfg` na NAS, znacznik `<uniqueid type="sudosync">` w plikach `.nfo`, formaty plików synchronizacji oraz nazwy modułów i klas.
- Paczka wydania nosi nazwę `kodibridge-by-sudoizm-2.1.4.zip` (wewnątrz nadal katalog `service.sudosync/`); aktualizator przyjmuje nowe i dotychczasowe nazwy paczek.
- Repozytorium przemianowane na `BreakTechEu/KodiBridge-by-Sudoizm`; plik `AGENTS.md` usunięty z repozytorium.
- Testy: aktualizacja oczekiwań tytułu okna postępu i adresów w danych testowych aktualizatora.

SudoSync 2.1.3
==============

- Trwały cache identyfikatorów NFO i optymalizacja sieci SMB (`kodi_rpc.py`, `sudosync_core.py`, `service.py`):
  - Wprowadzono plik trwały pamięci podręcznej `nfo_id_cache.json` w profilu wtyczki, zapisywany przy zamykaniu i odczytywany przy starcie; cache jest dodatkowo automatycznie seedowany z manifestu `assign_ids_manifest.json`.
  - Wyeliminowano odczytywanie setek/tysięcy plików `.nfo` przez sieć SMB po każdym restarcie Kodi (skrócenie czasu skanowania z 30–80 sekund do poniżej 0.5 sekundy).
  - Dodano 300-sekundowy debounce dla automatycznego sprawdzania i nadawania brakujących SudoSync ID w `sudosync_core.py`.
- Naprawa publikacji snapshotu i tworzenia katalogów (`kodi_vfs.py`, `catalog.py`):
  - `KodiVFSBackend.mkdirs()` sprawdza istnienie katalogu przed i po wywołaniu `xbmcvfs.mkdirs()` i zwraca `True`, jeśli katalog już istnieje. Eliminuje to błąd `SnapshotCatalogError("Cannot create shared clients directory")` po migracji z v1 lub gdy katalog `clients/` na NAS już istnieje.
  - Dodano mechanizm 3-krotnego ponawiania operacji `rename()` dla ścieżek sieciowych SMB w `kodi_vfs.py` w celu radzenia sobie z chwilowymi blokadami uchwytów plików przez serwer/klienta SMB.
- Ujednolicenie statusu w GUI („Pokaż status”) z silnikiem v2 (`sudosync_core.py`, `service.py`):
  - Dodano funkcję `update_local_status_from_v2()`, która bezpośrednio aktualizuje `status.json` danymi ze snapshotu v2 (liczba filmów, odcinków, ścieżka do pliku snapshotu na NAS, znacznik czasu, liczba zastosowanych zmian oraz najwyższy numer SudoSync ID w sieci). Okno statusu w Kodi natychmiast pokazuje aktualne dane po starcie.
- Integracja dwusilnikowa bez błędów braku peerów v1 (`sudosync_core.py`):
  - Gdy w sieci nie ma jeszcze co najmniej dwóch snapshotów w starym formacie v1 (np. peery przeszły na format v2), funkcja `build_live_report` zwraca bezpieczny stan `live_idle` zamiast rzucać wyjątkiem `RuntimeError` i wprowadzać usługę w pętlę błędu/backoffu.
- Testy:
  - Rozszerzono `tests/test_v2_nfo_cache_and_recover.py` o testy trwałego cache NFO, odzyskiwania z manifestu, idempotencji `mkdirs()`, aktualizacji `status.json` z v2 oraz bezpiecznego zachowania `build_live_report` bez peerów v1 (wszystkie 315 testów zaliczonych).

SudoSync 2.1.2
==============

- Naprawa opóźnionych/niepowstających snapshotów po starcie Kodi i poprawki po audycie zewnętrznym:
  - `service.py`: start usługi wykonuje tylko odzyskiwanie sesji v2 (`V2RuntimeComponents.recover()`), bez pełnego skanu biblioteki i NFO; skan wykonuje raz pierwszy cykl synchronizacji (wcześniej skan był wykonywany dwukrotnie przed pierwszym snapshotem, 45-90 s).
  - `service.py`: prawidłowa obsługa statusu `deferred` przy odzyskiwaniu sesji v2 (bezpieczne odroczenie synchronizacji startowej zamiast przejścia do zapisu) oraz pełna zasada fail-closed w `_initial_snapshot_and_analyse` (przerwanie inicjalizacji dla `blocked`, `deferred`, `aborted`, nieoczekiwanych statusów i wyjątków w `recover()`).
  - `runtime.py`: kanoniczne pobieranie i walidacja `client_id` w `V2RuntimeComponents.recover()` z fallbackiem do `service_runtime._client_id`.
  - `kodi_rpc.py`: cache odczytów NFO obejmuje wszystkie pozycje; negatywny cache (brak NFO) ma bezpieczny limit TTL 300 s (nowe pliki NFO dodane poza Kodi są wykrywane bez konieczności restartu); cache jest czyszczony natychmiast po zakończeniu skanu/czyszczenia biblioteki.
  - CI: dostosowanie runnera GitHub Actions do `ubuntu-22.04` dla bezbłędnej obsługi testów w środowisku Python 3.8.
  - Testy: `tests/test_v2_nfo_cache_and_recover.py`.

SudoSync 2.1.1
==============

- Poprawki stabilności i odporności po audycie zewnętrznym (Claude Sonnet 5.5 High):
  - Eliminacja gorącej pętli usługi przy błędach silnika v1 (`service.py`): przechwytywanie wyjątków z `run_live_sync_cycle` w `_execute_integrated_live_cycle` i przekazywanie statusu `busy` z `error` do mechanizmu backoffu (`max(live_poll, 30)` s), z zachowaniem powiadomień UI o zmianach zatwierdzonych w tym samym cyklu przez v2 oraz asekuracyjnym backoffem w głównym `except` pętli usługi.
  - Odciążenie NAS i ochrona przed zapętleniem pytań o aktualizację (`sudosync_core.py`): usunięcie odczytów z NAS wewnątrz `maybe_check_github_update_daily` (wersję sieciową sprawdza co 60 s pętla dzierżawy w `sudosync_bootstrap.py`) oraz zapamiętywanie odrzuconej wersji (`last_declined_github_version` w `status.json`), zapobiegające powtórnemu pytaniu po wybraniu opcji „Później”.
  - Normalizacja ocen użytkownika (`kodi_rpc.py`): zamiana `userrating: None` na `0` w `_validate_sync_details` dla pełnej zgodności z JSON-RPC Kodi.
  - Publikacja snapshotu przy odroczeniu (`runtime.py`): publikowanie lokalnego snapshotu na NAS również w przypadku stanu `deferred` transakcji (np. rozpoczęcie odtwarzania w trakcie cyklu), o ile stan lokalny uległ zmianie.
  - Bezpieczne maskowanie poświadczeń URL (`kodi_vfs.py`): automatyczne ukrywanie haseł (`user:***@`) bezpośrednio w komunikatach wyjątków `KodiVFSBackendError` oraz polu `last_live_error`.
  - Higiena kodu i zgodność z Pythonem 3.12: zastąpienie przestarzałego `datetime.utcnow()` przez `datetime.now(timezone.utc)` w `session.py`, usunięcie nieużywanych importów i zmiennych w `runtime.py`, `catalog.py`, `default.py` i `sudosync_core.py`.

SudoSync 2.1.0
==============

- Wydanie produkcyjne architektury v2 (`runtime.py`, `engine.py`, `snapshot.py`, `kodi_rpc.py`, `kodi_vfs.py`, `sudosync_bootstrap.py`, `sudosync_core.py`, `service.py`):
  - Utworzenie i walidacja pełnej struktury katalogów transakcyjnych na NAS (`transactions/`, `transactions/backups`, `transactions/journals`) podczas przygotowywania udziału sieciowego (`ensure_remote_layout`) oraz automatyczne tworzenie brakujących katalogów nadrzędnych przy zapisie w `KodiVFSBackend.write_text`.
  - Strażnik wersji w sieci lokalnej (`_discover_highest_network_addon_version`, `is_network_addon_version_newer`, `enforce_network_version_guard`): wykrywanie najwyższej wersji wtyczki z `SudoSync.cfg` (`min_addon_version`), `active_kodi_lock.json` (`.bak`) oraz rejestru `clients` w `system/config.json`.
  - Dzierżawa pojedynczego aktywnego Kodi (`active_kodi_lock.json`) z heartbeatem co 60 s i automatycznym zwalnianiem w `finally`.
  - Zachowywanie listy aktywnych identyfikatorów rekordów (`kept_kodi_ids_out`) podczas budowy snapshotu v2 (`build_snapshot`).

SudoSync 2.0.13
===============

- Naprawa synchronizacji zmian pomiędzy Android TV a Windows PC (`kodi_vfs.py`, `kodi_rpc.py`, `sudosync_bootstrap.py`, `sudosync_core.py`, `service.py`):
  - Obejście błędu Windows SMB `Error 1219` (`ERROR_SESSION_CREDENTIAL_CONFLICT`) w Kodi na Windows: gdy zasób UNC (`\\host\share`) jest już zamontowany w sesji Windows (np. jako dysk sieciowy pod inną literą lub sesją), operacje plikowe i katalogowe (`listdir`, `mkdirs`, `exists`, odczyt/zapis JSON i NFO) korzystają bezpośrednio z natywnego dostępu UNC systemu Windows oraz fallbacku do URL-a pozbawionego osadzonych poświadczeń, zapobiegając zwracaniu pustej listy peerów `([], [])` z folderu `clients/`.
  - Naprawa inicjalizacji lokalnego rejestru `live_registry.json` w `_ensure_client_enrolled_and_initialized` (zapis wymaganego klucza `"schema_version": 1`) oraz automatyczna migracja rejestrów utworzonych w wersji 2.0.12 w `_read_live_registry` i `collect_live_snapshot` (eliminacja pętli `client_needs_enrollment` / `registry_not_bootstrapped`).
  - Ochrona przed utratą zdarzeń `Player.OnStop` oraz `VideoLibrary.OnUpdate` w `service.py`: użycie licznika sekwencji `dirty_seq` zapobiega skasowaniu flagi `monitor.dirty` po zakończeniu długiego cyklu synchronizacji, jeśli w trakcie jego trwania użytkownik zakończył odtwarzanie lub wystawił ocenę.
  - Pamięć podręczna identyfikatorów `.nfo` (`_nfo_id_cache` w `KodiJsonRpcAdapter` oraz zachowywanie wpisów z `sudosync` w `_NFO_ID_CACHE` w `sudosync_core.py`): wyeliminowanie wielokrotnego odczytu ponad 1000 plików `.nfo` przez SMB w każdym cyklu LIVE (skrócenie cyklu z ~165 s do pojedynczych sekund).

SudoSync 2.0.12
===============

- Automatyczne, ciche nadawanie SudoSync ID po skanowaniu biblioteki wideo (`service.py`, `sudosync_core.py`):
  - Przechwytywanie zdarzenia `onScanFinished` dla biblioteki wideo w `SudoSyncMonitor` z 3-sekundowym debouncingiem w celu uniknięcia blokowania wątku zdarzeń Kodi.
  - Tryb niewidoczny (`silent=True`) w `assign_sudosync_ids`: całkowite wyłączenie okien modalnych, pasków postępu i powiadomień UI (`xbmcgui.Dialog`), raportowanie postępu wyłącznie w `kodi.log` oraz `assign_ids_manifest.json`.
  - Ochrona współbieżności w sieci lokalnej (blokada NAS `assign_ids.lock` i atomowa monotoniczna rezerwacja numerów ID w `update_shared_config`) z mechanizmem retry/backoff (10 s) w pętli usługi w przypadku zajętości blokady przez inne urządzenie Kodi.
  - Natychmiastowa publikacja zaktualizowanego snapshotu v2 na serwer NAS po przydzieleniu nowych identyfikatorów, zapewniająca natychmiastową dostępność nowych pozycji dla pozostałych instancji Kodi w sieci domowej.

SudoSync 2.0.11
===============

- Rozwiązanie problemu plików multi-episode NFO (`kodi_rpc.py`): automatyczne dopasowywanie identyfikatorów z bloków `<episodedetails>` do odpowiednich rekordów bazy Kodi na podstawie numeru sezonu (`<season>`) i odcinka (`<episode>`).
- Kwalifikacja tożsamości wspólnych identyfikatorów SudoSync w plikach multi-episode (`snapshot.py`): odcinki dzielące wspólny identyfikator z pliku NFO są jednoznacznie rozróżniane przyrostkiem `:s{SS}e{EE}` (np. `mazury-000320:s01e01` i `mazury-000320:s01e02`), całkowicie eliminując błąd `SnapshotBuildError`.
- Odporność na zduplikowane identyfikatory SudoSync (`snapshot.py`): w razie wystąpienia identycznego duplikatu rejestrowane jest ostrzeżenie `logger.warning`, a pierwszy rekord jest zachowywany bez przerywania budowy snapshotu.
- Łagodna obsługa konfliktów identyfikatorów w NFO vs Kodi (`kodi_rpc.py`): rozbieżności zewnętrznych scraperów lub identyfikatora SudoSync nie rzucają już wyjątku `KodiRpcError`, lecz logują ostrzeżenie ze ścieżką pliku i przyjmują wartości z pliku NFO na dysku jako nadrzędne.
- Odporny odczyt plików JSON ze współdzielonych zasobów SMB (`sudosync_core.py:_read_vfs_json`): dodano pętlę ponawiania prób (3 próby z pauzą 200 ms) w przypadku chwilowego odczytu pustego pliku podczas rotacji/zapisu przez drugi proces oraz automatyczny fallback do pliku `.bak`.
- Odporne ładowanie snapshotów węzłów w katalogu (`catalog.py:load_peers`): uszkodzone pliki lub nieprawidłowe nazwy plików peerów są bezpiecznie pomijane z ostrzeżeniem w logu bez awarii całego katalogu.

SudoSync 2.0.10
===============

- Nadrzędność unikalnego `sudosync` ID w walidacji tożsamości snapshotów (`sudosync_v2/snapshot.py`, `identity.py`): duplikaty kluczy zewnętrznych (`tmdb`, `imdb`, `tvdb`, `trakt`) przy różnych plikach w bibliotece posiadających odrębne SudoSync ID nie blokują już tworzenia snapshotów ani synchronizacji LIVE (rejestrowane jest jedynie ostrzeżenie w logu).
- Odporne parsowanie plików `.nfo` typu multi-episode (`sudosync_core.py`, `sudosync_v2/kodi_rpc.py`): obsługa plików z wieloma blokami `<episodedetails>` obok siebie bez błędu XML `junk after document element`.
- Poprawka układu okna podsumowania operacji przypisywania ID w `default.py`: statystyki zmodyfikowanych pozycji i ostatniego numeru ID wyświetlane są w pierwszych wierszach, a nazwa pliku manifestu na końcu w formie skróconej, zapobiegając ucinaniu liczb przez skórki Kodi.

SudoSync 2.0.9
==============

- Odporniejszy zapis plików JSON na udziałach SMB/NAS (`_write_vfs_json`): kopia zapasowa `.bak` wykonywana przez kopiowanie zamiast zmiany nazwy żywego pliku oraz ponawianie podmiany (5 prób z narastającą pauzą). Eliminuje błąd `Cannot rotate existing file: .../config.json`, który przerywał nadawanie SudoSync ID po kilkudziesięciu pozycjach.

SudoSync 2.0.8
==============

- Poprawka zapisu pliku blokady `lock_info.json` na udziałach SMB/NAS: bezpośredni zapis VFS bez wywoływania operacji `rename`, która na niektórych serwerach SMB kończyła się błędem 'Cannot rotate existing file'.
- Bezpieczniejsze zakładanie blokady konfiguracyjnej: sprawdzenie braku istnienia `.lockdir` przed `mkdirs` oraz wygaszanie osieroconych blokad bez poprawnego znacznika czasu po 10 sekundach.
- Usunięcie nieobsługiwanego w Kodi 21 pola `imdbnumber` z parametrów zapytania JSON-RPC `VideoLibrary.GetEpisodes` (eliminacja błędu -32602 'Invalid params' w pętli synchronizacji bieżącej LIVE).
- Obsługa błędów w GUI: w razie niepowodzenia rezerwacji licznika SudoSync ID wyświetlane jest wyraźne okno dialogowe z treścią błędu (z zamaskowanymi poświadczeniami) zamiast cichego zakończenia i błędnego raportu o anulowaniu przez użytkownika.

SudoSync 2.0.7
==============

- Bezpieczny, atomowy zapis JSON w `sudosync_bootstrap.py` (`_write_json_file`), np. dla `SudoSync.cfg`:
  - najpierw zapis i weryfikacja pliku `.tmp` (istnieje i ma rozmiar większy od zera),
  - kopia zapasowa `.bak` z bezwzględnym sprawdzeniem wyniku `xbmcvfs.copy` - przy niepowodzeniu zapis jest przerywany, `.tmp` usuwany, a oryginał pozostaje nietknięty,
  - oryginał jest usuwany dopiero po potwierdzonej kopii `.bak`, a przy niepowodzeniu `rename` automatycznie przywracany z `.bak`.
- Weryfikacja integralności aktualizacji z GitHub Releases (`sudosync_core.py`): pobrany ZIP jest sprawdzany sumą SHA-256 przed rozpakowaniem. Oczekiwany skrót pochodzi z pola `digest` assetu, z treści wydania lub z towarzyszącego pliku `.sha256`. Niezgodność (lub brak skrótu) odrzuca aktualizację, a pobrany plik jest usuwany.
- Ochrona przed ZIP-bomb: limit 500 plików, 50 MB łącznie i 20 MB na plik, sprawdzany na podstawie nagłówków ZIP przed ekstrakcją oraz strumieniowo w trakcie wypakowywania.
- Poprawiony opis w CHANGELOG: wpis o weryfikacji RSA-2048 (wersja 2.0.0) nie odpowiadał kodowi - rzeczywisty mechanizm to HTTPS + SHA-256 + walidacja manifestu i struktury archiwum.
- CI (GitHub Actions): macierz Pythona 3.8, 3.10, 3.11, 3.12 w `ci.yml` i `v2-ci.yml`.
- Dokumentacja testu na Kodi (`docs/TEST_NA_KODI.md`): rozdzielono Wariant A (bezpieczny test na istniejącej bibliotece, bez ruszania `.SudoSync`) i Wariant B (izolowana czysta instalacja, wyłącznie środowisko laboratoryjne).

SudoSync 2.0.6
==============

- Pojedyncze modalne okno dialogowe postępu (`DialogProgress`) z aktywnym przyciskiem „Anuluj”:
  - Zastąpiono znikające powiadomienia narożne i okna w tle jednym modalnym oknem `xbmcgui.DialogProgress` na pierwszym planie, płynnie współdzielonym i aktualizowanym pomiędzy obiema czasochłonnymi fazami (Faza 1: odczyt i skanowanie biblioteki, Faza 2: nadawanie identyfikatorów SudoSync ID).
  - Wyświetlanie opisu bieżącego etapu, licznika pozycji `(X / Y)`, aktualnie przetwarzanego tytułu oraz wyraźnej informacji o automatycznym zamknięciu okna po zakończeniu operacji (`#32080`–`#32083` w `strings.po`).
  - Gwarantowane automatyczne zamykanie okna w bloku `finally`.
- Optymalizacja wydajności fazy 2 (`_PreviewResult`):
  - Wynik fazy 1 zachowuje pobrane elementy biblioteki (`.collected_items`), dzięki czemu faza 2 unika powtórnego czasochłonnego skanowania biblioteki przez JSON-RPC.
- Bezpieczna procedura anulowania i wycofywania transakcji (Graceful Abort & Rollback):
  - Regularne sprawdzanie stanu anulowania (`dialog.iscanceled()` oraz `xbmc.Monitor().abortRequested()`) w pętlach skanowania, odczytu NFO i zapisu identyfikatorów.
  - Anulowanie w fazie 1: natychmiastowe przerwanie generowania planu i bezpieczne pominięcie fazy 2.
  - Anulowanie w fazie 2: dokończenie bieżącej operacji atomowej, przerwanie pętli, oznaczenie manifestu `"cancelled": True`, bezwzględne zwolnienie blokady `assign_ids.lock` w `finally`.
  - Mechanizm transakcyjny v2 (`TransactionRunner`): bezpieczne wycofanie zmodyfikowanych pozycji do stanu `before`, oznaczenie statusu dziennika `"aborted"` i zwolnienie znacznika sesji.
  - Menedżer kontekstu (`__enter__` / `__exit__`) w `LocalServiceGuard`.

SudoSync 2.0.5
==============

- Atomowa rezerwacja wspólnego licznika SudoSync ID przed zapisem NFO:
  - Aktualizacja `SudoSync.cfg` (`network_settings.sudosync_id_last_number`) oraz `system/config.json` (`network_settings.sudosync_id_last_number` i `sudosync_id_last_number`) odbywa się atomowo wewnątrz tej samej blokady konfiguracyjnej (`update_shared_config`), z monotonicznym zachowaniem najwyższego numeru (`max(existing, target)`).
  - Przed zapisaniem każdego nowego identyfikatora do pliku `.nfo` (zanim zmodyfikowany zostanie plik na dysku/NAS), kandydat numeru jest najpierw trwale rezerwowany we wspólnym liczniku sieciowym na NAS oraz zapisywany w manifeście (`assign_ids_manifest.json` oraz `sudosync_id_manifest.json`). W razie niepowodzenia rezerwacji proces natychmiast przerywa działanie bez modyfikowania pliku `.nfo` (tryb fail-closed).
  - Gwarantuje to, że nawet przy nagłej awarii w trakcie indeksowania licznik na NAS jest zawsze `>=` najwyższemu numerowi w plikach `.nfo`, wykluczając duplikację ID na innych Kodi z częściowym dostępem do biblioteki.
- Lokalna i sieciowa blokada współbieżności wokół `assign_sudosync_ids`:
  - Wdrożono atomową blokadę procesu przypisywania identyfikatorów (`_acquire_assign_ids_lock` / `_release_assign_ids_lock`) w profilu lokalnym (`assign_ids.lock`) oraz w katalogu sieciowym NAS (`system/assign_ids.lock`) z mechanizmem automatycznego usuwania osieroconych blokad (TTL 1800 s) i odświeżaniem znacznika czasu w pętli.
  - Wywołanie równoległe w tle (`auto_mode=True`) cicho pomija przebieg i zwraca `0`, a wywołanie ręczne z GUI (`auto_mode=False`) wyświetla powiadomienie ostrzegawcze, że operacja już trwa w tle, i zwraca `0`.
  - Blok `try ... finally` zapewnia bezwzględne zwolnienie blokady po zakończeniu lub w razie wyjątku.
- Bezwzględne nadawanie SudoSync ID:
  - Identyfikator SudoSync ID jest nadawany wszystkim pozycjom wideo w bibliotece jako niezależny, równoległy identyfikator sieci lokalnej, niezależnie od obecności identyfikatorów zewnętrznych (IMDb, TMDb, TVDb, Trakt itp.).
  - Jedynym wyjątkiem są pozycje posiadające już niepusty identyfikator typu `sudosync` (zarówno w bazie Kodi, jak i w plikach `.nfo`), które są pomijane w celu ochrony przed nadpisaniem.
  - Podczas wstrzykiwania do istniejących plików `.nfo` zachowywane są wszystkie dotychczasowe tagi `<uniqueid>`, a nowy znacznik otrzymuje `default="false"` (jeżeli w pliku istnieje już jakikolwiek tag `default="true"`) lub `default="true"` (jeżeli w pliku nie było jeszcze znacznika domyślnego).
- Naprawa błędu JSON-RPC `-32602: Invalid params` w `VideoLibrary.GetEpisodes`:
  - W Kodi 21 usunięto przekazywanie parametru `"sort"` przy zapytaniu o całą kolekcję odcinków, eliminując błąd transportu JSON-RPC `-32602` i umożliwiając bezproblemowe pobieranie odcinków oraz budowanie podglądu synchronizacji. Deterministyczna kolejność zachowywana jest po stronie Pythona (sortowanie po `episodeid`).
- Komunikat startowy i informacja w GUI przed długim skanowaniem biblioteki:
  - W akcji przypisywania SudoSync ID (`assignids`), natychmiast przed rozpoczęciem skanowania biblioteki i plików NFO, wyświetlane jest modalne okno informacyjne oraz powiadomienie toast, ostrzegające o możliwym długim czasie trwania analizy (od kilku do kilkunastu minut przy dużej bibliotece na NAS) i zalecające nieprzerywanie pracy do momentu pojawienia się podsumowania.
  - Dodano pełne tłumaczenia w `strings.po` (pl_PL oraz en_GB).

SudoSync 2.0.4
==============

Bezawaryjna praca wielu instancji Kodi o różnym dostępie do zasobów wideo (np. częściowy vs pełny dostęp do udziałów NAS) oraz sekwencyjne, współdzielone numerowanie identyfikatorów SudoSync ID:
- Współdzielony licznik identyfikatorów `sudosync_id_last_number` zapisywany w konfiguracji sieciowej (`SudoSync.cfg` oraz `system/config.json`) i synchronizowany pomiędzy wszystkimi instancjami Kodi w sieci. Każde urządzenie wie, do jakiego numeru `SudoSync ID` (`{prefix}-{num:06d}`) zostały już przydzielone identyfikatory.
- Automatyczne nadawanie `SudoSync ID` nowym zasobom bez silnego identyfikatora podczas zbierania snapshotów (`_collect_initial_snapshot` oraz `collect_live_snapshot`), również wtedy, gdy dany zasób wideo występuje wyłącznie na jednym konkretnym urządzeniu Kodi.
- Bezawaryjne indeksowanie po stronie kolejnego urządzenia Kodi z szerszym dostępem do zasobów:
  - odświeżanie pamięci podręcznej `_NFO_ID_CACHE` przed każdym odczytem biblioteki, budowaniem bezpiecznej mapy tożsamości i przydzielaniem ID,
  - wstępne skanowanie istniejących plików `.nfo` na NAS przed nadawaniem nowych numerów (ochrona przed nadpisaniem lub duplikacją ID utworzonych wcześniej przez inne Kodi, nawet jeśli lokalna baza SQLite Kodi jeszcze ich nie zaimportowała),
  - obsługa istniejących plików `.nfo` zawierających jedynie słabe znaczniki `<uniqueid>` (np. `type="unknown"` lub `type="local"`) — dopisanie silnego identyfikatora `sudosync` bez błędu i bez naruszania plików posiadających już silne ID (`imdb`, `tmdb`, `tvdb`, `trakt`, `sudosync`),
  - wzbogacanie `get_movie_details()` i `get_episode_details()` w adapterze `KodiJsonRpcAdapter` (v2) o identyfikatory z plików `.nfo`, co zapobiega błędom weryfikacji transakcji przed odświeżeniem lokalnej bazy SQLite Kodi,
  - bezkonfliktowe łączenie stanu początkowego (`lc=0, seq=0`) w planerach `merge.py` (v2) i `sudosync_merge.py` (v1), gdy jedno urządzenie posiada już historię oglądania zasobu, a drugie urządzenie (z szerszym dostępem) dopiero zaindeksowało ten zasób jako nieobejrzany.

SudoSync 2.0.0
==============

Przebudowa architektury SudoSync (architektura v2) oraz kluczowe usprawnienia bezpieczeństwa i stabilności. Zgodnie z założeniami projektowymi, w usłudze Kodi z modułów v2 na starcie uruchamiane są jedynie procedury odzyskiwania oraz diagnostyczny podgląd (preview), podczas gdy zwykła synchronizacja nadal prowadzona jest sprawdzoną ścieżką v1:
- Nowe moduły domeny v2 przygotowane pod synchronizację: ścisła walidacja schematów snapshotów (`schema.py`), konserwatywne dopasowywanie tożsamości mediów (`identity.py`, znormalizowane typy, silne aliasy) oraz czytanie plików `.nfo` przez Kodi VFS (`kodi_vfs.py`).
- Silnik planowania i deterministycznego rozwiązywania konfliktów na poziomie poszczególnych pól (`planning.py`, `merge.py`) wykorzystywany do bezpiecznego podglądu synchronizacji (dry-run/preview) przy starcie usługi Kodi (`service.py`).
- Odporność podglądu synchronizacji przy starcie na uszkodzone pliki NFO (pomijanie i raportowanie błędów) oraz respektowanie sygnału przerwania (abortRequested).
- Silnik transakcyjny z dziennikiem zamiaru i rotacją kopii zapasowych (`transaction.py`, `transaction_store.py`) oraz mechanizmem markerów sesji (`session.py`) — wykorzystywany przy starcie usługi do weryfikacji stanu i bezpiecznego odzyskiwania przerwanych transakcji; nie jest jeszcze używany w zwykłej synchronizacji (która działa ścieżką v1).
- Opcjonalna blokada współdzielona na poziomie systemu operacyjnego (`native_shared_lock.py`) zabezpieczona przed ucieczką przez dowiązania symboliczne — pozostaje niepodłączona w uzgodnionym sekwencyjnym modelu pracy (jedno urządzenie Kodi naraz).
- Nowy katalog snapshotów współdzielonych (`catalog.py`) z weryfikacją historii i wersji pól.
- Konfigurator pierwszego uruchomienia (bootstrap) oparty na `SudoSync.cfg`, weryfikacji dostępu do zasobu sieciowego i obsłudze unikalnych identyfikatorów SudoSync ID z rozdzieleniem identyfikatora sieciowego od aliasu UI.
- Weryfikacja integralności pakietów aktualizacji: HTTPS, walidacja manifestu `addon.xml` i struktury archiwum oraz natychmiastowe blokowanie startu w razie odrzucenia paczki (weryfikacja sumy SHA-256 dodana w 2.0.7; wcześniej błędnie opisywana jako podpis RSA-2048).
- Ujednolicenie licencji do GPL-3.0-or-later oraz usunięcie zapisów o ograniczeniu użytku.
- Poprawki z 14.10.2026:
  - Naprawa podwójnie zakodowanych polskich znaków w komunikatach dialogowych oraz dodanie automatycznego testu kodowania UTF-8.
  - Usunięcie sztywnej ścieżki-wartownika (`SPECIAL_REMOTE_SENTINEL`) z kreatora bootstrapu i modułu głównego.
  - Zwalnianie blokady singletonu usługi lokalnej (`service.py` / `local_service_guard.py`) w bloku `finally` wokół wykonania usługi (nie tylko przez `atexit`).
  - Usprawnienie parsera wersji `_numeric_version` z pełnym porównywaniem etapów wersji przedwydaniowych (`alpha < beta < rc < final`, np. `beta2 > beta`).
- Poprawki i uzupełnienia z 16.10.2026:
  - Domknięcie pełnego cyklu synchronizacji w runtime v2 (`sync_cycle`, `publish_local_snapshot`, `initialization_preview`, `apply_initialization`) z ochroną przed pętlą zwrotną (`apply_plan_to_snapshot`, zachowanie zwycięskich `target_versions`) oraz kwarantanną skanowania/nowych pozycji (`suppress_local_changes`, wersja zerowa `lc=0, seq=0` dla nowo wykrytych mediów).
  - Naprawa krytycznego błędu `NameError: name 'secure_map' is not defined` podczas aplikowania zmian w `run_live_sync_cycle` w `sudosync_core.py`.
  - Usunięcie 7-dniowego limitu wieku snapshotów w `_validate_snapshot` i `_validate_remote_snapshot` (obsługa nadrabiania zaległości po długim wyłączeniu urządzenia Kodi przy zachowaniu blokady zegarów z przyszłości) oraz bezpieczne ignorowanie plików snapshotów v2 w `read_remote_snapshots`.
  - Łączenie identyfikatorów z bazy Kodi (JSON-RPC) z identyfikatorami z plików `.nfo` (`_record` i `_get_secure_local_identity_map` w `sudosync_core.py`).
  - Usunięcie martwego kodu w `_read_json_file` w `sudosync_bootstrap.py`.
  - Kontrola tożsamości przy zapisie (`_apply_one_planned_item`) działa w trybie fail-closed: elementy planu (`build_live_plan` oraz `build_dry_run`) zawierają posortowaną listę aliasów rekordu klienta, a brak aliasów po stronie planu lub lokalnej mapy przerywa zapis przed wywołaniem JSON-RPC.
  - Jawne logowanie ostrzeżeń (`LOGWARNING`) przy błędach odczytu filmów lub odcinków podczas budowania bezpiecznej mapy tożsamości (`_get_secure_local_identity_map`).
  - Obsługa znaczników czasu `generated_at` z milisekundami w `_validate_remote_snapshot` (blokada zegarów z przyszłości o tolerancji 1 godziny działa również dla snapshotów LIVE).
  - Dodanie testów jednostkowych ścieżki zapisu LIVE i weryfikacji tożsamości (`tests/test_live_apply_identity.py`).
  - Pierwsza publikacja snapshotu klienta w katalogu v2 (`_record_versions` przy `previous_snapshot is None`) przypisuje wszystkim polom wersje zerowe (`lc=0, seq=0`), zapobiegając nadpisywaniu historii peerów przez nowo dołączone urządzenie.
  - Wywołanie `publish_local_snapshot` w `_initial_snapshot_and_analyse` bramkowane parametrem `init_completed=True` (brak publikacji lokalnego snapshotu do v2 przed ukończeniem inicjalizacji).
  - Publikacja snapshotu po zaaplikowaniu inicjalizacji bazowej (`_sync_v2_after_initial_apply`) z jawnym `suppress_local_changes=True`, zapobiegającym podbijaniu wersji pól przejętych ze snapshotu bazy.
  - Mechanizm backoffu po błędzie lub blokadzie cyklu LIVE (`_live_retry_delay_seconds` w `service.py` z minimalnym opóźnieniem `max(live_poll, 30)` sekund) z zachowaniem flag `dirty` na kolejną próbę.
  - Zestaw testów jednostkowych weryfikujących wersje zerowe pierwszego snapshotu, scenariusz audytu z peerem, brak publikacji przed inicjalizacją, backoff pętli usługi i kontrolę flag (`tests/test_v2_first_publish_and_backoff.py`).
  - Rozszerzenie backoffu w pętli usługi (`_live_retry_delay_seconds` w `service.py`) o wynik `busy` bez błędu i blokady (stała `LIVE_BUSY_RETRY_SECONDS = 10` s) wraz z testami jednostkowymi (`tests/test_v2_busy_backoff.py`).

SudoSync 1.1.0 (v2 Beta)
======================

Dodano eksperymentalną obsługę "SudoSync ID" dla prywatnych materiałów wideo, które nie posiadają oficjalnego identyfikatora (IMDb/TMDb). SudoSync pozwala teraz wstrzykiwać własne unikalne ID prosto do plików `.nfo` po stronie współdzielonej biblioteki.

SudoSync 1.0.0
==============

0.4.1 naprawia też mylący DRY RUN przy mieszance snapshotów 0.3/0.4: zamiast tysięcy pozornych zmian oceny null -> 0 raport pokazuje oczekiwanie na aktualizację klientów.

SudoSync 0.4.x — historia wersji testowej

Local Kodi watch-state synchronization via a shared NAS folder.

The LIVE synchronization engine activates only after the shared
initialization is marked completed. Before that, the 0.3 safe initial workflow
remains in force.

LIVE synchronized fields:
- playcount / watched-unwatched state;
- lastplayed;
- resume position/total (including clearing resume);
- userrating 1-10 after initialization. Historical pre-initialization ratings
  outside 6/7/8 remain ignored until the user actually changes that rating.

Safety / conflict model:
- JSON-RPC only; never reads/writes Kodi SQLite/MyVideos directly;
- strong IDs (IMDb/TMDb/TVDb/Trakt) remain the cross-device identity;
- ambiguous ID groups and unidentified records remain skipped;
- verified local/network mirrors are supported and all local copies receive the
  winning state;
- each field has its own version (timestamp + sequence + client ID), so a newer
  real user change can lower playcount, clear resume, clear/change a rating, etc.;
- remote writes keep the winning version and therefore do not bounce back as a
  new local event (feedback-loop guard);
- new library items and scan/NFO-import changes get a deliberately old version,
  so they cannot overwrite remembered shared state;
- no writes are performed while Kodi is actively playing video;
- continuous applies keep a bounded rolling pre-live snapshot backup instead of
  producing unlimited full backups;
- a local cycle lock prevents double-running the same sync on one Kodi.

Operation:
- live synchronization defaults ON after completed initialization;
- local user changes normally trigger a cycle about 2 seconds after Kodi notifications;
- other clients are polled every 60 seconds by default (configurable 30-600 s);
- Player.OnStop triggers a prompt cycle;
- during VideoLibrary scan, user-change detection is suppressed; scan/NFO changes
  cannot become authoritative merely because they were imported;
- while upgrading from 0.3, 0.4 waits until every known client has written a
  versioned LIVE snapshot before any background LIVE write is allowed.

Shared path defaults to empty (configured via first-run setup wizard).

Existing 0.3 protections retained:
- explicit base-device selection and clear-before-replace rule;
- one-shot initial write safety interlock;
- two confirmations and pre-initial-write full backup;
- visible progress notifications for manual writes;
- self-update from the hidden .SudoSync folder.


0.4.2-alpha: powiadomienia LIVE (wysłano/odebrano), domyślnie włączone; ochrona nowszego lokalnego lastplayed/resume przed regresją; poprawka wyścigu skan biblioteki vs Player.OnStop.
0.4.3-alpha: powiadomienia LIVE tylko po odebraniu/zastosowaniu danych z innego Kodi; brak komunikatu na źródle; przy synchronizacji podczas startu komunikat odbiorczy jest opóźniony o 12 s, by nie zginął wśród komunikatów uruchomieniowych.

0.4.4-alpha: naprawa propagacji zmiany już istniejącej oceny; zdarzenie VideoLibrary.OnUpdate po skanie nie jest już mylone z kwarantanną skanu. Dodatkowo komunikat odbiorczy LIVE jest wymuszany tylko po faktycznym zastosowaniu zmian z innego Kodi.


1.0.0: pierwsze wydanie produkcyjne; logika synchronizacji zgodna z przetestowanym 0.4.4-alpha, bez zmian formatu danych wymagających ponownej inicjalizacji.
