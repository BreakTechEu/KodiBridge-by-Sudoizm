# -------------------------------------------------------------------------
# SudoSync for Kodi
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
# -------------------------------------------------------------------------
"""Dependency-injected read-only synchronization preview engine for v2.

This layer deliberately does not publish snapshots or mutate Kodi. A later
transaction coordinator must acquire verified cross-process exclusion, create
backups/journal state, apply writes through JSON-RPC, verify them, and only then
commit new snapshots.
"""
from __future__ import absolute_import

import logging

from .kodi_rpc import OperationAborted, invoke_with_abort, is_aborted
from .planning import adopt_recovered_versions, build_sync_plan
from .initialization import build_initialization_plan
from .identity import matching_kinds
from .snapshot import (
    build_snapshot, external_id_coverage, kodibridge_id_coverage, report_kodibridge_id_coverage,
    split_external_items,
)

logger = logging.getLogger(__name__)


class SyncEngineError(RuntimeError):
    """The read-only synchronization preview could not be built safely."""


def _max_logical_clock(snapshots):
    maximum = 0
    for snapshot in snapshots:
        if not isinstance(snapshot, dict):
            continue
        for key in ("movies", "episodes"):
            for record in snapshot.get(key, []):
                versions = record.get("versions", {}) if isinstance(record, dict) else {}
                for version in versions.values():
                    if isinstance(version, dict) and type(version.get("lc")) is int:
                        maximum = max(maximum, version["lc"])
    return maximum


class SyncEngine(object):
    """Create a read-only preview from Kodi plus stored snapshots.

    load_previous_local() returns this client's last published local snapshot
    or None. load_peer_snapshots() returns validated candidate peer snapshots.
    Neither callback may silently convert I/O/parse errors into an empty result.
    """

    def __init__(self, kodi, client_id, client_name, load_previous_local,
                 load_peer_snapshots, max_records=100000, abort_requested=None,
                 sudosync_only=False, renumbered_ids=None, external_only=False,
                 recovered=None):
        if kodi is None:
            raise ValueError("kodi adapter is required")
        if not callable(load_previous_local) or not callable(load_peer_snapshots):
            raise ValueError("snapshot loader callbacks are required")
        self._kodi = kodi
        self._client_id = client_id
        self._client_name = client_name
        self._load_previous_local = load_previous_local
        self._load_peer_snapshots = load_peer_snapshots
        self._max_records = max_records
        self._abort_requested = abort_requested
        # bool or zero-argument callable (the network setting may change at runtime)
        self._sudosync_only = sudosync_only
        # bool or zero-argument callable: the mode without KodiBridge ID. Only
        # items with an external ID of their own are synchronized and a
        # KodiBridge ID present in a .nfo is not used.
        self._external_only = external_only
        # dict or zero-argument callable: KodiBridge IDs replaced by the
        # duplicate repair (old ID -> new IDs), read from the NAS
        self._renumbered_ids = renumbered_ids
        # KodiBridge ID coverage of the last library read (see snapshot.kodibridge_id_coverage)
        self.last_coverage = None
        # Writes of a transaction that had to be recovered (recovery.RecoveredWrites)
        self._recovered = recovered

    def _adopt_recovered(self, snapshot):
        """Fields written by a recovered transaction get the versions of their sources.

        The transaction published nothing before it stopped; without this the
        snapshot would show its writes as fresh local edits with a newer clock
        than their source. Returns the number of fields changed, never raises.
        """
        if self._recovered is None or not isinstance(snapshot, dict):
            return 0
        try:
            changed = adopt_recovered_versions(snapshot, self._recovered.pending())
        except Exception as exc:
            logger.warning("Writes of the recovered transaction keep local versions: %s", exc)
            return 0
        if changed:
            logger.info("%d field(s) written by the recovered transaction keep the versions of their sources", changed)
        return changed

    def _renumbered(self):
        try:
            value = self._renumbered_ids() if callable(self._renumbered_ids) else self._renumbered_ids
        except Exception as exc:
            logger.debug("Renumbered KodiBridge IDs unavailable: %s", exc)
            return None
        return value if isinstance(value, dict) else None

    def _record_coverage(self, movies, episodes):
        """Store KodiBridge ID coverage of the library just read (never fails the cycle)."""
        try:
            if self._is_external_only():
                coverage = external_id_coverage(movies, episodes)
            else:
                coverage = kodibridge_id_coverage(movies, episodes)
            coverage["unreadable_nfo"] = len(list(getattr(self._kodi, "skipped_nfos", []) or []))
            self.last_coverage = coverage
            report_kodibridge_id_coverage(self._client_id, coverage)
        except Exception as exc:
            logger.debug("KodiBridge ID coverage not computed: %s", exc)

    def _is_sudosync_only(self):
        return bool(self._sudosync_only() if callable(self._sudosync_only) else self._sudosync_only)

    def _is_external_only(self):
        if self._is_sudosync_only():
            return False
        return bool(self._external_only() if callable(self._external_only) else self._external_only)

    def _identity_kinds(self):
        return matching_kinds(self._is_sudosync_only(), self._is_external_only())

    def _library_view(self, movies, episodes):
        """Items that take part in synchronization in the current mode."""
        if not self._is_external_only():
            return movies, episodes
        return (split_external_items(movies, "movie")[0] if isinstance(movies, list) else movies,
                split_external_items(episodes, "episode")[0] if isinstance(episodes, list) else episodes)

    def preview(self, abort_requested=None, suppress_local_changes=False):
        """Return a candidate snapshot and plan without publishing or writing."""
        abort = abort_requested if abort_requested is not None else self._abort_requested
        if hasattr(self._kodi, "clear_skipped_nfos"):
            self._kodi.clear_skipped_nfos()
        movies = []
        episodes = []
        try:
            if is_aborted(abort):
                raise OperationAborted("Preview aborted before start")
            if invoke_with_abort(self._kodi.is_video_playing, abort):
                skipped_nfos = list(getattr(self._kodi, "skipped_nfos", []))
                return {
                    "active": False,
                    "aborted": False,
                    "reason": "video_playing",
                    "snapshot": None,
                    "plan": None,
                    "skipped_nfos": skipped_nfos,
                    "skipped_nfo_count": len(skipped_nfos),
                }
            if is_aborted(abort):
                raise OperationAborted("Preview aborted before reading movies")
            try:
                movies = invoke_with_abort(self._kodi.get_movies, abort)
            except OperationAborted as exc:
                movies = exc.partial_items
                raise

            if is_aborted(abort):
                raise OperationAborted("Preview aborted before reading episodes")
            try:
                episodes = invoke_with_abort(self._kodi.get_episodes, abort)
            except OperationAborted as exc:
                episodes = exc.partial_items
                raise

            self._record_coverage(movies, episodes)
            movies, episodes = self._library_view(movies, episodes)

            if is_aborted(abort):
                raise OperationAborted("Preview aborted before loading previous snapshot")
            previous = invoke_with_abort(self._load_previous_local, abort)

            if is_aborted(abort):
                raise OperationAborted("Preview aborted before loading peer snapshots")
            peers = invoke_with_abort(self._load_peer_snapshots, abort)

            if previous is not None and previous.get("client", {}).get("id") != self._client_id:
                raise SyncEngineError("previous local snapshot belongs to a different client")
            if not isinstance(peers, (list, tuple)):
                raise SyncEngineError("peer snapshot loader did not return a list")
            peers = list(peers)
            if any(snapshot.get("client", {}).get("id") == self._client_id for snapshot in peers):
                raise SyncEngineError("peer snapshot list unexpectedly includes this client")
            logical_clock = _max_logical_clock(([previous] if previous else []) + peers)

            if is_aborted(abort):
                raise OperationAborted("Preview aborted before building snapshot")
            local_kodi_ids = {"movie": [], "episode": []}
            candidate = build_snapshot(
                movies,
                episodes,
                self._client_id,
                self._client_name,
                previous_snapshot=previous,
                renumbered_ids=self._renumbered(),
                logical_clock=logical_clock,
                max_records=self._max_records,
                suppress_local_changes=bool(suppress_local_changes),
                kept_kodi_ids_out=local_kodi_ids,
            )
            self._adopt_recovered(candidate)

            if is_aborted(abort):
                raise OperationAborted("Preview aborted before building sync plan")
            plan = build_sync_plan(
                candidate,
                peers,
                local_kodi_ids,
                max_records=self._max_records,
                identity_kinds=self._identity_kinds(),
            )
            skipped_nfos = list(getattr(self._kodi, "skipped_nfos", []))
            return {
                "active": True,
                "aborted": False,
                "reason": "",
                "snapshot": candidate,
                "previous_snapshot": previous,
                "plan": plan,
                "skipped_nfos": skipped_nfos,
                "skipped_nfo_count": len(skipped_nfos),
            }
        except OperationAborted as exc:
            skipped_nfos = list(getattr(self._kodi, "skipped_nfos", []))
            partial_movies = movies or getattr(exc, "partial_items", [])
            candidate = None
            try:
                partial_movies, partial_episodes = self._library_view(
                    partial_movies if isinstance(partial_movies, list) else [],
                    episodes if isinstance(episodes, list) else [],
                )
                candidate = build_snapshot(
                    partial_movies,
                    partial_episodes,
                    self._client_id,
                    self._client_name,
                    max_records=self._max_records,
                )
            except Exception:
                candidate = None
            return {
                "active": False,
                "aborted": True,
                "reason": "aborted",
                "snapshot": candidate,
                "plan": None,
                "skipped_nfos": skipped_nfos,
                "skipped_nfo_count": len(skipped_nfos),
            }
        except SyncEngineError:
            raise
        except Exception as exc:
            raise SyncEngineError("Cannot safely build synchronization preview: {}".format(exc))

    def publish_local_snapshot(self, abort_requested=None, suppress_local_changes=False):
        """Build a local candidate snapshot from Kodi library and peer clocks without mutating Kodi.

        Unlike ``preview()``, this method does not abort when video is playing,
        allowing local playback progress to be published to the shared snapshot
        catalog while remote library writes remain deferred.
        """
        abort = abort_requested if abort_requested is not None else self._abort_requested
        if hasattr(self._kodi, "clear_skipped_nfos"):
            self._kodi.clear_skipped_nfos()
        movies = []
        episodes = []
        try:
            if is_aborted(abort):
                raise OperationAborted("Local snapshot build aborted before start")
            try:
                movies = invoke_with_abort(self._kodi.get_movies, abort)
            except OperationAborted as exc:
                movies = exc.partial_items
                raise
            if is_aborted(abort):
                raise OperationAborted("Local snapshot build aborted before reading episodes")
            try:
                episodes = invoke_with_abort(self._kodi.get_episodes, abort)
            except OperationAborted as exc:
                episodes = exc.partial_items
                raise
            self._record_coverage(movies, episodes)
            movies, episodes = self._library_view(movies, episodes)
            if is_aborted(abort):
                raise OperationAborted("Local snapshot build aborted before loading previous snapshot")
            previous = invoke_with_abort(self._load_previous_local, abort)
            if is_aborted(abort):
                raise OperationAborted("Local snapshot build aborted before loading peer snapshots")
            peers = invoke_with_abort(self._load_peer_snapshots, abort)
            if previous is not None and previous.get("client", {}).get("id") != self._client_id:
                raise SyncEngineError("previous local snapshot belongs to a different client")
            if not isinstance(peers, (list, tuple)):
                raise SyncEngineError("peer snapshot loader did not return a list")
            peers = list(peers)
            logical_clock = _max_logical_clock(([previous] if previous else []) + peers)
            if is_aborted(abort):
                raise OperationAborted("Local snapshot build aborted before building snapshot")
            candidate = build_snapshot(
                movies,
                episodes,
                self._client_id,
                self._client_name,
                previous_snapshot=previous,
                renumbered_ids=self._renumbered(),
                logical_clock=logical_clock,
                max_records=self._max_records,
                suppress_local_changes=bool(suppress_local_changes),
            )
            self._adopt_recovered(candidate)
            skipped_nfos = list(getattr(self._kodi, "skipped_nfos", []))
            return {
                "active": True,
                "aborted": False,
                "snapshot": candidate,
                "previous_snapshot": previous,
                "skipped_nfos": skipped_nfos,
                "skipped_nfo_count": len(skipped_nfos),
            }
        except OperationAborted:
            skipped_nfos = list(getattr(self._kodi, "skipped_nfos", []))
            return {
                "active": False,
                "aborted": True,
                "snapshot": None,
                "skipped_nfos": skipped_nfos,
                "skipped_nfo_count": len(skipped_nfos),
            }
        except SyncEngineError:
            raise
        except Exception as exc:
            raise SyncEngineError("Cannot safely build local snapshot: {}".format(exc))

    def initialization_preview(self, base_snapshot, abort_requested=None):
        """Build a one-time base-to-this-Kodi preview without writing anything."""
        abort = abort_requested if abort_requested is not None else self._abort_requested
        if hasattr(self._kodi, "clear_skipped_nfos"):
            self._kodi.clear_skipped_nfos()
        movies = []
        episodes = []
        try:
            if is_aborted(abort):
                raise OperationAborted("Initialization preview aborted before start")
            if invoke_with_abort(self._kodi.is_video_playing, abort):
                skipped_nfos = list(getattr(self._kodi, "skipped_nfos", []))
                return {
                    "active": False,
                    "aborted": False,
                    "reason": "video_playing",
                    "snapshot": None,
                    "plan": None,
                    "skipped_nfos": skipped_nfos,
                    "skipped_nfo_count": len(skipped_nfos),
                }
            if is_aborted(abort):
                raise OperationAborted("Initialization preview aborted before reading movies")
            try:
                movies = invoke_with_abort(self._kodi.get_movies, abort)
            except OperationAborted as exc:
                movies = exc.partial_items
                raise

            if is_aborted(abort):
                raise OperationAborted("Initialization preview aborted before reading episodes")
            try:
                episodes = invoke_with_abort(self._kodi.get_episodes, abort)
            except OperationAborted as exc:
                episodes = exc.partial_items
                raise

            movies, episodes = self._library_view(movies, episodes)

            if is_aborted(abort):
                raise OperationAborted("Initialization preview aborted before loading previous snapshot")
            previous = invoke_with_abort(self._load_previous_local, abort)

            if previous is not None and previous.get("client", {}).get("id") != self._client_id:
                raise SyncEngineError("previous local snapshot belongs to a different client")
            logical_clock = _max_logical_clock(([previous] if previous else []) + [base_snapshot])

            if is_aborted(abort):
                raise OperationAborted("Initialization preview aborted before building snapshot")
            local_kodi_ids = {"movie": [], "episode": []}
            candidate = build_snapshot(
                movies,
                episodes,
                self._client_id,
                self._client_name,
                previous_snapshot=previous,
                renumbered_ids=self._renumbered(),
                logical_clock=logical_clock,
                max_records=self._max_records,
                kept_kodi_ids_out=local_kodi_ids,
            )
            self._adopt_recovered(candidate)

            if is_aborted(abort):
                raise OperationAborted("Initialization preview aborted before building initialization plan")
            plan = build_initialization_plan(
                base_snapshot,
                candidate,
                local_kodi_ids,
                max_records=self._max_records,
                identity_kinds=self._identity_kinds(),
            )
            skipped_nfos = list(getattr(self._kodi, "skipped_nfos", []))
            return {
                "active": True,
                "aborted": False,
                "reason": "",
                "snapshot": candidate,
                "previous_snapshot": previous,
                "plan": plan,
                "skipped_nfos": skipped_nfos,
                "skipped_nfo_count": len(skipped_nfos),
            }
        except OperationAborted as exc:
            skipped_nfos = list(getattr(self._kodi, "skipped_nfos", []))
            partial_movies = movies or getattr(exc, "partial_items", [])
            candidate = None
            try:
                partial_movies, partial_episodes = self._library_view(
                    partial_movies if isinstance(partial_movies, list) else [],
                    episodes if isinstance(episodes, list) else [],
                )
                candidate = build_snapshot(
                    partial_movies,
                    partial_episodes,
                    self._client_id,
                    self._client_name,
                    max_records=self._max_records,
                )
            except Exception:
                candidate = None
            return {
                "active": False,
                "aborted": True,
                "reason": "aborted",
                "snapshot": candidate,
                "plan": None,
                "skipped_nfos": skipped_nfos,
                "skipped_nfo_count": len(skipped_nfos),
            }
        except SyncEngineError:
            raise
        except Exception as exc:
            raise SyncEngineError("Cannot safely build initialization preview: {}".format(exc))
