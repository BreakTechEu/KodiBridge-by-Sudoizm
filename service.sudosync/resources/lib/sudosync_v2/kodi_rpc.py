# -------------------------------------------------------------------------
# SudoSync for Kodi
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
# -------------------------------------------------------------------------
"""Small, mockable Kodi JSON-RPC adapter for SudoSync v2.

This module intentionally has no import-time dependency on xbmc. Production
code passes xbmc.executeJSONRPC as the transport; unit tests use a fake.
"""
from __future__ import absolute_import

import inspect
import json
import logging
import math
import posixpath
import re
import time
import xml.etree.ElementTree as ET

from . import ID_SCHEME
from .identity import internal_id_kind, internal_ids_from_external, normalize_identifier

logger = logging.getLogger(__name__)

NEGATIVE_NFO_CACHE_TTL = 300.0


def is_aborted(abort_requested):
    if abort_requested is None:
        return False
    if callable(abort_requested):
        return bool(abort_requested())
    checker = getattr(abort_requested, "abortRequested", None)
    if callable(checker):
        return bool(checker())
    checker_dialog = getattr(abort_requested, "iscanceled", None)
    if callable(checker_dialog):
        return bool(checker_dialog())
    return False


def progress_listener(abort_requested):
    """Progress report offered by the abort check, if any.

    The service hands the readers an abort check that can also show progress
    (kodibridge_activity.Activity); every other check has no such method.
    """
    method = getattr(type(abort_requested), "report_progress", None)
    if not callable(method):
        return None
    return getattr(abort_requested, "report_progress", None)


def accepts_abort_requested(fn):
    """Check if callable explicitly accepts abort_requested or **kwargs."""
    if not callable(fn):
        return False
    try:
        sig = inspect.signature(fn)
    except (ValueError, TypeError):
        return False
    for param in sig.parameters.values():
        if param.name == "abort_requested":
            return True
        if param.kind == inspect.Parameter.VAR_KEYWORD:
            return True
    return False


def invoke_with_abort(fn, abort_requested, *args, **kwargs):
    """Invoke callable passing abort_requested only if accepted by signature."""
    if accepts_abort_requested(fn):
        kwargs["abort_requested"] = abort_requested
    return fn(*args, **kwargs)



# 2: identifiers read from <uniqueid type="kodibridge"> (2.2.12). Older caches
# hold the legacy sequential IDs and are discarded.
NFO_CACHE_VERSION = 2

class OperationAborted(RuntimeError):
    """Operation was aborted by abortRequested signal."""

    def __init__(self, message="Operation aborted", partial_items=None):
        super(OperationAborted, self).__init__(message)
        self.partial_items = partial_items if partial_items is not None else []


class NfoSizeLimitError(ValueError):
    """Metadata file exceeds configured size limit."""


class NfoConflictError(ValueError):
    """Metadata file has conflicting identifiers."""


class NfoDtdError(ValueError):
    """Metadata file declares a DOCTYPE or entities; never parsed (entity expansion)."""


# Kodi and scrapers never write DOCTYPE or ENTITY declarations into .nfo
# files. Refusing them before parsing keeps entity-expansion payloads
# ("billion laughs") away from expat, whatever its version on the device.
XML_DTD_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


def has_xml_dtd(text):
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("utf-8", errors="replace")
    return bool(XML_DTD_RE.search(str(text or "")))


class NfoEmptyError(ValueError):
    """Metadata file is empty."""



MOVIE_PROPERTIES = (
    "title", "year", "imdbnumber", "uniqueid", "playcount", "lastplayed",
    "resume", "rating", "userrating", "file",
)
EPISODE_PROPERTIES = (
    "title", "season", "episode", "showtitle", "uniqueid",
    "playcount", "lastplayed", "resume", "rating", "userrating", "file",
    "tvshowid",
)
_SYNC_FIELDS = frozenset(("playcount", "lastplayed", "resume", "userrating"))


class KodiRpcError(RuntimeError):
    """Kodi JSON-RPC transport, protocol, or method error.

    ``code`` is the JSON-RPC error code when Kodi answered with an error
    object, otherwise None.
    """

    def __init__(self, message, code=None):
        super(KodiRpcError, self).__init__(message)
        self.code = code


class LibraryChangedError(KodiRpcError):
    """The library changed while it was being read (usually a running scan).

    Transient: the next cycle reads it again once the library has settled.
    """

    transient = True


# Kodi answers GetMovieDetails/GetEpisodeDetails for a library ID that no
# longer exists with "Invalid params" (the ID fails Kodi's parameter check).
JSONRPC_INVALID_PARAMS = -32602


def is_missing_item_error(exc):
    """True when a details call failed because the Kodi library ID does not exist."""
    return isinstance(exc, KodiRpcError) and getattr(exc, "code", None) == JSONRPC_INVALID_PARAMS


def _kodi_identifiers(record, media_type):
    """Identifiers of a Kodi record before its .nfo is read.

    ``uniqueid`` is the source and ``imdbnumber`` completes it. When the two
    disagree (a changed scraper left the old number), ``uniqueid`` wins. Until
    2.5.0 such a record stopped the snapshot of the whole library.
    """
    kodi_ids = internal_ids_from_external(record.get("uniqueid"))
    if record.get("imdbnumber"):
        imdb = normalize_identifier("imdb", record.get("imdbnumber"))
        if imdb is not None:
            if "imdb" in kodi_ids and normalize_identifier("imdb", kodi_ids["imdb"]) != imdb:
                item_desc = record.get("file") or record.get("label") or str(
                    record.get("movieid") or record.get("episodeid") or media_type)
                logger.warning(
                    "Kodi returned conflicting IMDb identifiers for %s (uniqueid: %s, imdbnumber: %s); keeping uniqueid value",
                    item_desc, kodi_ids["imdb"], imdb,
                )
            else:
                kodi_ids["imdb"] = imdb
    return kodi_ids


class KodiJsonRpcAdapter(object):
    """Kodi JSON-RPC wrapper with bounded pagination and strict response checks."""

    def __init__(self, execute_jsonrpc, page_size=500, max_records=100000,
                 nfo_reader=None, max_nfo_bytes=256 * 1024,
                 abort_requested=None, negative_nfo_ttl=NEGATIVE_NFO_CACHE_TTL,
                 cache_path=None, on_nfo_cached=None):
        if not callable(execute_jsonrpc):
            raise ValueError("execute_jsonrpc must be callable")
        if type(page_size) is not int or not 1 <= page_size <= 5000:
            raise ValueError("page_size must be between 1 and 5000")
        if type(max_records) is not int or not 1 <= max_records <= 1000000:
            raise ValueError("max_records must be between 1 and 1000000")
        if nfo_reader is not None and not callable(nfo_reader):
            raise ValueError("nfo_reader must be callable when provided")
        if type(max_nfo_bytes) is not int or not 1 <= max_nfo_bytes <= 4 * 1024 * 1024:
            raise ValueError("max_nfo_bytes must be between 1 byte and 4 MiB")
        self._execute_jsonrpc = execute_jsonrpc
        self._page_size = page_size
        self._max_records = max_records
        self._nfo_reader = nfo_reader
        self._max_nfo_bytes = max_nfo_bytes
        self._abort_requested = abort_requested
        self._negative_nfo_ttl = float(negative_nfo_ttl)
        self._cache_path = cache_path
        self._on_nfo_cached = on_nfo_cached
        self._dirty_cache = False
        self._skipped_nfos = []
        self._nfo_id_cache = {}
        self._request_id = 0
        self._load_persistent_cache()

    @property
    def skipped_nfos(self):
        return list(self._skipped_nfos)

    def clear_skipped_nfos(self):
        self._skipped_nfos = []

    def clear_nfo_cache(self):
        self._nfo_id_cache.clear()
        self._dirty_cache = True
        if self._cache_path:
            # Leave an empty cache file instead of none: a missing file makes
            # the next start seed the cache from assign_ids_manifest.json,
            # which may hold IDs changed since (repair, rollback).
            try:
                import os
                parent = os.path.dirname(self._cache_path)
                if parent and not os.path.isdir(parent):
                    os.makedirs(parent, exist_ok=True)
                tmp_path = self._cache_path + ".tmp"
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump({"version": NFO_CACHE_VERSION, "items": []}, f)
                os.replace(tmp_path, self._cache_path)
            except Exception:
                try:
                    import os
                    if os.path.isfile(self._cache_path):
                        os.remove(self._cache_path)
                except Exception:
                    pass

    @staticmethod
    def _cache_path_stem(path):
        clean = re.sub(r"^([a-zA-Z][a-zA-Z0-9+.-]*://)[^/@\s]+@", r"\1", str(path or "").strip())
        clean = clean.replace("\\", "/").casefold()
        if "." in clean.rsplit("/", 1)[-1]:
            return clean.rsplit(".", 1)[0]
        return clean

    def invalidate_nfo_cache_paths(self, media_paths):
        """Drop cached NFO identifiers only for the specified media or .nfo paths."""
        targets = set()
        for p in media_paths or ():
            if isinstance(p, str) and p.strip():
                clean = re.sub(r"^([a-zA-Z][a-zA-Z0-9+.-]*://)[^/@\s]+@", r"\1", p.strip()).replace("\\", "/").casefold()
                targets.add(clean)
                targets.add(self._cache_path_stem(p))
        if not targets:
            return 0
        to_delete = [
            k for k in self._nfo_id_cache
            if isinstance(k, tuple) and len(k) >= 2 and (
                re.sub(r"^([a-zA-Z][a-zA-Z0-9+.-]*://)[^/@\s]+@", r"\1", str(k[1] or "").strip()).replace("\\", "/").casefold() in targets
                or self._cache_path_stem(k[1]) in targets
            )
        ]
        for k in to_delete:
            del self._nfo_id_cache[k]
        if to_delete:
            self._dirty_cache = True
            self._save_persistent_cache()
        return len(to_delete)

    def _load_persistent_cache(self):
        if not self._cache_path:
            return
        try:
            import os
            if not os.path.isfile(self._cache_path):
                profile_dir = os.path.dirname(self._cache_path)
                manifest_path = os.path.join(profile_dir, "assign_ids_manifest.json")
                if os.path.isfile(manifest_path):
                    with open(manifest_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    if (not isinstance(data, dict) or data.get("rolled_back_at")
                            or data.get("id_scheme") != ID_SCHEME):
                        return
                    # A later duplicate repair changed some of these IDs.
                    repair_path = os.path.join(profile_dir, "repair_ids_manifest.json")
                    if os.path.isfile(repair_path):
                        try:
                            with open(repair_path, "r", encoding="utf-8") as f:
                                repair = json.load(f)
                        except Exception:
                            return
                        if (not isinstance(repair, dict)
                                or str(repair.get("generated_at") or "") >= str(data.get("generated_at") or "")):
                            return
                    now = time.time()
                    for item in data.get("modified") or []:
                        if not isinstance(item, dict) or item.get("rolled_back"):
                            continue
                        f_path = item.get("file") or ""
                        sid = item.get("sudosync_id") or ""
                        typ = item.get("type") or "movie"
                        if f_path and sid:
                            stem = f_path[:-4] if f_path.lower().endswith(".nfo") else f_path
                            ids = {"sudosync": sid}
                            self._nfo_id_cache[(typ, f_path, None, None)] = (ids, now)
                            self._nfo_id_cache[(typ, stem, None, None)] = (ids, now)
                            if callable(self._on_nfo_cached):
                                self._on_nfo_cached(stem, typ, ids)
                            self._dirty_cache = True
                return

            with open(self._cache_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            now = time.time()
            if not isinstance(data, dict) or data.get("version") != NFO_CACHE_VERSION:
                # A cache from before 2.2.12 holds the old sequential IDs.
                self._dirty_cache = True
                return
            items = data.get("items") or []
            for item in items:
                if not isinstance(item, dict):
                    continue
                k = item.get("key")
                ids = item.get("ids")
                if isinstance(k, list) and len(k) == 4 and isinstance(ids, dict) and ids:
                    cache_key = (k[0], k[1], k[2], k[3])
                    self._nfo_id_cache[cache_key] = (dict(ids), now)
                    if callable(self._on_nfo_cached):
                        self._on_nfo_cached(k[1], k[0], dict(ids))
        except Exception as exc:
            logger.warning("Failed to load persistent NFO cache: %s", exc)

    def _save_persistent_cache(self):
        if not self._cache_path or not self._dirty_cache:
            return
        try:
            import os
            parent = os.path.dirname(self._cache_path)
            if parent and not os.path.isdir(parent):
                os.makedirs(parent, exist_ok=True)
            entries = []
            for cache_key, entry in self._nfo_id_cache.items():
                if isinstance(entry, tuple) and len(entry) == 2:
                    ids, _ = entry
                    if isinstance(ids, dict) and ids:
                        entries.append({
                            "key": [cache_key[0], cache_key[1], cache_key[2], cache_key[3]],
                            "ids": ids,
                        })
            tmp_path = self._cache_path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump({"version": NFO_CACHE_VERSION, "items": entries}, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self._cache_path)
            self._dirty_cache = False
        except Exception as exc:
            logger.warning("Failed to save persistent NFO cache: %s", exc)

    def _is_aborted(self, abort_requested=None):
        target = abort_requested if abort_requested is not None else self._abort_requested
        return is_aborted(target)

    def _record_nfo_error(self, path, reason):
        entry = {"path": path, "reason": str(reason)}
        self._skipped_nfos.append(entry)
        logger.warning("Skipping corrupted metadata file %s: %s", path, reason)

    def _nfo_paths(self, media_path, media_type):
        if not isinstance(media_path, str) or not media_path.strip():
            return ()
        folder, filename = posixpath.split(media_path.replace("\\", "/"))
        stem = filename.rsplit(".", 1)[0] if "." in filename else filename
        candidates = [posixpath.join(folder, stem + ".nfo")]
        if media_type == "movie":
            movie_nfo = posixpath.join(folder, "movie.nfo")
            if movie_nfo not in candidates:
                candidates.append(movie_nfo)
        return tuple(candidates)

    def _read_single_nfo(self, path, season=None, episode=None):
        raw = self._nfo_reader(path, self._max_nfo_bytes)
        if raw is None:
            return None
        if raw == "" or raw == b"":
            raise NfoEmptyError("Metadata file is empty: " + path)
        if isinstance(raw, bytes):
            if len(raw) > self._max_nfo_bytes:
                raise NfoSizeLimitError("Metadata file exceeds configured size limit: " + path)
            raw = raw.decode("utf-8-sig")
        elif isinstance(raw, str):
            if len(raw.encode("utf-8")) > self._max_nfo_bytes:
                raise NfoSizeLimitError("Metadata file exceeds configured size limit: " + path)
            if raw.startswith("\ufeff"):
                raw = raw.lstrip("\ufeff")
        else:
            raise ValueError("Metadata reader returned an invalid value for " + path)
        if has_xml_dtd(raw):
            raise NfoDtdError("Metadata file declares DOCTYPE or ENTITY, not parsed: " + path)
        try:
            root = ET.fromstring(raw)
        except ET.ParseError:
            try:
                stripped_raw = re.sub(r'^\s*<\?xml[^>]*\?>', '', raw, flags=re.IGNORECASE).strip()
                root = ET.fromstring("<root>\n" + stripped_raw + "\n</root>")
            except Exception:
                raise

        target_scope = root
        if season is not None and episode is not None:
            ep_blocks = root.findall(".//episodedetails") if root.tag == "root" else ([root] if root.tag == "episodedetails" else root.findall("episodedetails"))
            for block in ep_blocks:
                s_text = block.findtext("season")
                e_text = block.findtext("episode")
                if s_text is not None and e_text is not None:
                    try:
                        if int(s_text) == int(season) and int(e_text) == int(episode):
                            target_scope = block
                            break
                    except (ValueError, TypeError):
                        if str(s_text).strip() == str(season).strip() and str(e_text).strip() == str(episode).strip():
                            target_scope = block
                            break

        identifiers = {}
        find_target = "uniqueid" if target_scope != root else (".//uniqueid" if root.tag == "root" else "uniqueid")
        for node in target_scope.findall(find_target):
            kind = internal_id_kind(node.attrib.get("type"))
            if not kind:
                continue
            value = normalize_identifier(kind, node.text)
            if value is not None:
                if kind in identifiers and identifiers[kind] != value:
                    if root.tag == "root":
                        continue
                    raise NfoConflictError("Metadata file has conflicting {} identifiers: {}".format(kind, path))
                identifiers[kind] = value

        if target_scope != root:
            t_elem = target_scope.findtext("tmdbid")
            if t_elem:
                val = normalize_identifier("tmdb", t_elem)
                if val:
                    identifiers["tmdb"] = val
            i_elem = target_scope.findtext("id")
            if i_elem:
                val = normalize_identifier("imdb", i_elem)
                if val:
                    identifiers["imdb"] = val

        if "sudosync" not in identifiers and target_scope != root:
            for node in root.findall(".//uniqueid"):
                if internal_id_kind(node.attrib.get("type")) == "sudosync":
                    v = normalize_identifier("sudosync", node.text)
                    if v is not None:
                        identifiers["sudosync"] = v
                        break

        return root, identifiers

    def _read_nfo_ids(self, media_path, media_type, season=None, episode=None, abort_requested=None):
        if self._nfo_reader is None:
            return {}
        cache_key = (media_type, media_path, season, episode) if isinstance(media_path, str) and media_path else None
        if cache_key is not None and cache_key not in self._nfo_id_cache and isinstance(media_path, str) and "." in media_path:
            stem = media_path.rsplit(".", 1)[0]
            stem_key = (media_type, stem, season, episode)
            if stem_key in self._nfo_id_cache:
                self._nfo_id_cache[cache_key] = self._nfo_id_cache[stem_key]
            elif season is not None or episode is not None:
                unqualified_key = (media_type, stem, None, None)
                if unqualified_key in self._nfo_id_cache:
                    self._nfo_id_cache[cache_key] = self._nfo_id_cache[unqualified_key]
        if cache_key is not None and cache_key in self._nfo_id_cache:
            entry = self._nfo_id_cache[cache_key]
            if isinstance(entry, tuple):
                cached_ids, cached_time = entry
                if cached_ids or (time.time() - cached_time) < self._negative_nfo_ttl:
                    return dict(cached_ids)
            elif isinstance(entry, dict):
                return dict(entry)
        had_error = False
        for path in self._nfo_paths(media_path, media_type):
            if self._is_aborted(abort_requested):
                raise OperationAborted("NFO reading aborted before " + path)
            try:
                res = self._read_single_nfo(path, season=season, episode=episode)
                if res is None:
                    continue
                root, identifiers = res
                if media_type == "movie":
                    tmdb_elem = root.findtext(".//tmdbid") if root.tag == "root" else root.findtext("tmdbid")
                    imdb_elem = root.findtext(".//id") if root.tag == "root" else root.findtext("id")
                    tmdb = normalize_identifier("tmdb", tmdb_elem)
                    legacy_imdb = normalize_identifier("imdb", imdb_elem)
                    for kind, value in (("tmdb", tmdb), ("imdb", legacy_imdb)):
                        if value is not None:
                            if kind in identifiers and identifiers[kind] != value:
                                raise NfoConflictError("Metadata file has conflicting {} identifiers: {}".format(kind, path))
                            identifiers[kind] = value
                if cache_key is not None and not had_error:
                    self._nfo_id_cache[cache_key] = (dict(identifiers), time.time())
                    if identifiers:
                        self._dirty_cache = True
                        if callable(self._on_nfo_cached):
                            try:
                                self._on_nfo_cached(media_path, media_type, dict(identifiers))
                            except Exception:
                                pass
                return identifiers
            except (IOError, OSError) as exc:
                reason = "Cannot read metadata file: {}".format(exc)
                self._record_nfo_error(path, reason)
                had_error = True
                continue
            except UnicodeDecodeError as exc:
                reason = "Metadata file is not valid UTF-8: {}".format(exc)
                self._record_nfo_error(path, reason)
                had_error = True
                continue
            except NfoSizeLimitError as exc:
                reason = "Metadata file exceeds configured size limit: {}".format(exc)
                self._record_nfo_error(path, reason)
                had_error = True
                continue
            except NfoConflictError as exc:
                reason = "Metadata file has conflicting identifiers: {}".format(exc)
                self._record_nfo_error(path, reason)
                had_error = True
                continue
            except NfoEmptyError as exc:
                reason = "Metadata file is empty: {}".format(exc)
                self._record_nfo_error(path, reason)
                had_error = True
                continue
            except (ET.ParseError, ValueError) as exc:
                reason = "Metadata file parsing error: {}".format(exc)
                self._record_nfo_error(path, reason)
                had_error = True
                continue
        if cache_key is not None and not had_error:
            # Negative result (no NFO present): cached with timestamp for TTL
            self._nfo_id_cache[cache_key] = ({}, time.time())
        return {}

    def _enrich_with_nfo(self, items, media_type, abort_requested=None, progress_callback=None):
        if self._nfo_reader is None:
            mapped = []
            for item in items:
                if isinstance(item, dict):
                    item = dict(item)
                    item["uniqueid"] = _kodi_identifiers(item, media_type)
                    # Merged into uniqueid above; left on the record it could disagree with it.
                    item.pop("imdbnumber", None)
                mapped.append(item)
            return mapped
        if progress_callback is None:
            progress_callback = progress_listener(abort_requested)
        enriched = []
        total = len(items)
        try:
            for idx, item in enumerate(items):
                if self._is_aborted(abort_requested):
                    raise OperationAborted("Item enrichment aborted", partial_items=enriched)
                if progress_callback:
                    progress_callback(idx, total, media_type, item)
                if not isinstance(item, dict):
                    raise KodiRpcError("Kodi returned an invalid {} library record".format(media_type))
                record = dict(item)
                kodi_ids = _kodi_identifiers(record, media_type)
                try:
                    nfo_ids = self._read_nfo_ids(
                        record.get("file"),
                        media_type,
                        season=record.get("season"),
                        episode=record.get("episode"),
                        abort_requested=abort_requested,
                    )
                except OperationAborted as exc:
                    exc.partial_items = enriched
                    raise
                for kind, value in nfo_ids.items():
                    current = normalize_identifier(kind, kodi_ids.get(kind))
                    if current is not None and current != value:
                        item_desc = record.get("file") or record.get("label") or str(record.get("movieid") or record.get("episodeid") or media_type)
                        if kind == "sudosync":
                            logger.warning(
                                "Kodi and NFO contain conflicting sudosync identifiers for '%s' (Kodi: %s, NFO: %s); treating NFO as authoritative",
                                item_desc,
                                current,
                                value,
                            )
                        else:
                            logger.warning(
                                "Kodi and NFO contain conflicting %s identifiers for '%s' (Kodi: %s, NFO: %s); preferring NFO value",
                                kind,
                                item_desc,
                                current,
                                value,
                            )
                    kodi_ids[kind] = value
                record["uniqueid"] = kodi_ids
                record.pop("imdbnumber", None)
                enriched.append(record)
                if progress_callback:
                    progress_callback(idx + 1, total, media_type, record)
        finally:
            self._save_persistent_cache()
        return enriched

    def call(self, method, params=None, abort_requested=None):
        if self._is_aborted(abort_requested):
            raise OperationAborted("JSON-RPC aborted before call: " + method)
        if not isinstance(method, str) or not method.strip() or any(ch.isspace() for ch in method):
            raise ValueError("method must be a non-empty JSON-RPC method name")
        if params is not None and not isinstance(params, dict):
            raise ValueError("params must be an object")
        self._request_id += 1
        request_id = self._request_id
        payload = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            payload["params"] = params
        try:
            raw = self._execute_jsonrpc(json.dumps(payload, ensure_ascii=False))
        except Exception as exc:
            raise KodiRpcError("Kodi JSON-RPC transport failed for {}: {}".format(method, exc))
        if isinstance(raw, bytes):
            try:
                raw = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise KodiRpcError("Kodi returned non-UTF-8 JSON-RPC data for {}: {}".format(method, exc))
        if not isinstance(raw, str):
            raise KodiRpcError("Kodi returned a non-text JSON-RPC response for {}".format(method))
        try:
            response = json.loads(raw)
        except (ValueError, TypeError) as exc:
            raise KodiRpcError("Kodi returned invalid JSON-RPC data for {}: {}".format(method, exc))
        if not isinstance(response, dict) or response.get("id") != request_id:
            raise KodiRpcError("Kodi returned a mismatched JSON-RPC response for {}".format(method))
        if "error" in response:
            error = response.get("error")
            if isinstance(error, dict):
                code, message = error.get("code"), error.get("message", "unknown error")
            else:
                code, message = None, "malformed JSON-RPC error"
            raise KodiRpcError("Kodi JSON-RPC {} failed ({}): {}".format(method, code, message), code=code)
        if "result" not in response:
            raise KodiRpcError("Kodi JSON-RPC response for {} has no result".format(method))
        return response["result"]

    def get_version(self):
        result = self.call("Application.GetProperties", {"properties": ["version", "name"]})
        if not isinstance(result, dict) or not isinstance(result.get("version"), dict):
            raise KodiRpcError("Application.GetProperties returned an invalid version")
        version = result["version"]
        parts = []
        for key in ("major", "minor", "patch"):
            value = version.get(key)
            if type(value) is not int or value < 0:
                raise KodiRpcError("Kodi returned an invalid version component: " + key)
            parts.append(value)
        return {"name": result.get("name", "Kodi"), "major": parts[0], "minor": parts[1], "patch": parts[2]}

    def _get_library_items(self, method, collection_key, properties, abort_requested=None, sort=None, progress_callback=None):
        all_items = []
        start = 0
        expected_total = None
        # A library changed while it is read can hand out one record twice
        # with the total unchanged (one item added, another removed).
        id_key = collection_key[:-1] + "id" if collection_key.endswith("s") else "id"
        seen_ids = set()
        while True:
            if self._is_aborted(abort_requested):
                raise OperationAborted("{} aborted during pagination".format(method), partial_items=all_items)
            end = start + self._page_size
            params = {
                "properties": list(properties),
                "limits": {"start": start, "end": end},
            }
            if sort is not None:
                params["sort"] = sort
            elif method != "VideoLibrary.GetEpisodes":
                params["sort"] = {"method": "title", "order": "ascending"}
            result = self.call(method, params, abort_requested=abort_requested)
            if not isinstance(result, dict) or not isinstance(result.get(collection_key), list):
                raise KodiRpcError("{} returned an invalid {} collection".format(method, collection_key))
            items = result[collection_key]
            limits = result.get("limits")
            total = limits.get("total") if isinstance(limits, dict) else None
            if total is not None:
                if type(total) is not int or total < 0:
                    raise KodiRpcError("{} returned an invalid total count".format(method))
                if total > self._max_records:
                    raise KodiRpcError("{} exceeds the configured library record limit".format(method))
                if expected_total is None:
                    expected_total = total
                elif total != expected_total:
                    raise LibraryChangedError("{} total changed during pagination; refusing an inconsistent snapshot".format(method))
            if len(all_items) + len(items) > self._max_records:
                raise KodiRpcError("{} exceeds the configured library record limit".format(method))
            for item in items:
                if self._is_aborted(abort_requested):
                    raise OperationAborted("{} aborted while processing items".format(method), partial_items=all_items)
                item_id = item.get(id_key) if isinstance(item, dict) else None
                if item_id is not None and item_id in seen_ids:
                    raise LibraryChangedError(
                        "{} returned record {} twice during pagination; refusing an inconsistent snapshot".format(
                            method, item_id))
                seen_ids.add(item_id)
                all_items.append(item)
                if progress_callback:
                    progress_callback(len(all_items), expected_total or len(all_items), collection_key, item)
            if expected_total is not None and len(all_items) > expected_total:
                raise KodiRpcError("{} returned more records than its reported total".format(method))
            if expected_total is not None and len(all_items) == expected_total:
                break
            if not items:
                if expected_total is None or len(all_items) >= expected_total:
                    break
                raise KodiRpcError("{} pagination stopped before all records were read".format(method))
            if expected_total is None and len(items) < self._page_size:
                break
            start += len(items)
        return all_items

    def get_movies(self, abort_requested=None, progress_callback=None):
        items = self._get_library_items(
            "VideoLibrary.GetMovies",
            "movies",
            MOVIE_PROPERTIES,
            abort_requested=abort_requested,
            sort={"method": "title", "order": "ascending"},
            progress_callback=progress_callback,
        )
        items.sort(key=lambda x: (x.get("movieid") or 0))
        return self._enrich_with_nfo(items, "movie", abort_requested=abort_requested, progress_callback=progress_callback)

    def get_episodes(self, abort_requested=None, progress_callback=None):
        items = self._get_library_items(
            "VideoLibrary.GetEpisodes",
            "episodes",
            EPISODE_PROPERTIES,
            abort_requested=abort_requested,
            sort=None,
            progress_callback=progress_callback,
        )
        items.sort(key=lambda x: (x.get("episodeid") or 0))
        return self._enrich_with_nfo(items, "episode", abort_requested=abort_requested, progress_callback=progress_callback)

    def get_movie_details(self, movie_id):
        if type(movie_id) is not int or movie_id < 1:
            raise ValueError("movie_id must be a positive local Kodi ID")
        result = self.call("VideoLibrary.GetMovieDetails", {
            "movieid": movie_id,
            "properties": list(MOVIE_PROPERTIES),
        })
        details = result.get("moviedetails") if isinstance(result, dict) else None
        if not isinstance(details, dict):
            raise KodiRpcError("VideoLibrary.GetMovieDetails returned invalid details")
        return self._enrich_with_nfo([details], "movie")[0]

    def get_episode_details(self, episode_id):
        if type(episode_id) is not int or episode_id < 1:
            raise ValueError("episode_id must be a positive local Kodi ID")
        result = self.call("VideoLibrary.GetEpisodeDetails", {
            "episodeid": episode_id,
            "properties": list(EPISODE_PROPERTIES),
        })
        details = result.get("episodedetails") if isinstance(result, dict) else None
        if not isinstance(details, dict):
            raise KodiRpcError("VideoLibrary.GetEpisodeDetails returned invalid details")
        return self._enrich_with_nfo([details], "episode")[0]

    def is_video_playing(self, abort_requested=None):
        if self._is_aborted(abort_requested):
            raise OperationAborted("Video playback check aborted")
        players = self.call("Player.GetActivePlayers", abort_requested=abort_requested)
        if not isinstance(players, list):
            raise KodiRpcError("Player.GetActivePlayers returned an invalid response")
        return any(isinstance(player, dict) and player.get("type") == "video" for player in players)

    @staticmethod
    def _validate_sync_details(details):
        if not isinstance(details, dict) or not details:
            raise ValueError("details must be a non-empty object")
        unknown = set(details) - _SYNC_FIELDS
        if unknown:
            raise ValueError("unsupported synchronized fields: " + ", ".join(sorted(unknown)))
        result = dict(details)
        if "playcount" in result and (type(result["playcount"]) is not int or result["playcount"] < 0):
            raise ValueError("playcount must be a non-negative integer")
        if "lastplayed" in result and not isinstance(result["lastplayed"], str):
            raise ValueError("lastplayed must be a string")
        if "userrating" in result:
            value = result["userrating"]
            if value is not None and (type(value) is not int or not 1 <= value <= 10):
                raise ValueError("userrating must be null or an integer from 1 to 10")
            if value is None:
                result["userrating"] = 0
        if "resume" in result:
            resume = result["resume"]
            if not isinstance(resume, dict) or set(resume) != {"position", "total"}:
                raise ValueError("resume must contain exactly position and total")
            for key in ("position", "total"):
                value = resume[key]
                if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                    raise ValueError("resume {} must be a finite non-negative number".format(key))
            if result["resume"]["position"] > result["resume"]["total"] + 2.0 and result["resume"]["total"] != 0:
                raise ValueError("resume position exceeds total duration")
        return result

    def set_movie_details(self, movie_id, details):
        if type(movie_id) is not int or movie_id < 1:
            raise ValueError("movie_id must be a positive local Kodi ID")
        validated = self._validate_sync_details(details)
        return self.call("VideoLibrary.SetMovieDetails", dict({"movieid": movie_id}, **validated))

    def set_episode_details(self, episode_id, details):
        if type(episode_id) is not int or episode_id < 1:
            raise ValueError("episode_id must be a positive local Kodi ID")
        validated = self._validate_sync_details(details)
        return self.call("VideoLibrary.SetEpisodeDetails", dict({"episodeid": episode_id}, **validated))
