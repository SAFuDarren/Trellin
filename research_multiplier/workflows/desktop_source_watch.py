"""Observe only the selected file locators of an active desktop project."""

from copy import deepcopy
from threading import Event, Lock, Thread
from typing import Any

from research_multiplier.storage.managed_workspaces import LibraryError
from research_multiplier.workflows.desktop_source import MAX_FILE_CHECKS, check_references, source_status


SAMPLE_INTERVAL = 1.0


class SourceObserver:
    """One bounded, read-only observer for the lifetime of a native workbench."""

    def __init__(self, library, project_id, *, interval=SAMPLE_INTERVAL):
        self._library = library
        self._project = project_id
        self._interval = interval
        self._stop = Event()
        self._lock = Lock()
        self._worker = Thread(target=self._run, name="trellin-source-observer", daemon=True)
        self._scope = None
        self._published_scope = None
        self._cache = {}
        self._results = {}
        self._offset = 0
        self._snapshot = self._result("checking", None, []) | {"generation": 0}

    def __enter__(self):
        self._worker.start()
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        with self._lock:
            self._stop.set()
        # A blocked filesystem call must not prevent the native app closing.
        # The worker cannot publish after stop and exits with the process.
        self._worker.join(timeout=self._interval)

    @property
    def generation(self):
        with self._lock:
            return self._snapshot["generation"]

    def snapshot(self):
        with self._lock:
            return deepcopy(self._snapshot)

    @property
    def project_id(self):
        return self._project

    def verified_inputs(self, reference_ids):
        """Independently check file digests when explicitly pinning work inputs."""
        return self._library.check_source_references(self._project, reference_ids)

    def capture_inputs(self, pins, byte_budget):
        """Read only the offer's selected files in their registered source."""
        return self._library.capture_source_inputs(self._project, pins, byte_budget)

    def source_mode(self, document=None):
        return self._library.source_mode(self._project, document)

    def source_workspace(self):
        return self._library.source_workspace(self._project)

    def apply_reviewed_patch(self, expected_revision, files, replacements, *, allowed_prefixes=()):
        return self._library.apply_reviewed_patch(
            self._project, expected_revision, files, replacements, allowed_prefixes=allowed_prefixes,
        )

    def retire_run_directory(self, *args, confirm):
        return self._library.retire_run_directory(self._project, *args, confirm=confirm)

    def describe_run_directory(self, mode, revision, files):
        return self._library.describe_run_directory(self._project, mode, revision, files)

    def use_run_directory(self, run, directory, files, previous, **output):
        return self._library.use_run_directory(self._project, run, directory, files, previous, **output)

    def check_pinned_source(self, expected_revision, files):
        return self._library.check_pinned_source(self._project, expected_revision, files)

    def current_snapshot(self):
        """Use only observations for the currently registered source and locators."""
        current = self._current_observation()
        return current[0] if current is not None else None

    def work_inputs(self):
        """List relative names and observed versions from one checked locator catalog."""
        current = self._current_observation()
        if current is None:
            return self._result("unavailable", None, [])
        observed, records = current
        paths = {record["id"]: record["path"] for record in records}
        return self._result("available", observed["revision"], [
            {"reference_id": row["reference_id"], "path": paths[row["reference_id"]],
             "status": row["status"], "sha256": row.get("sha256")}
            for row in observed["files"]
        ])

    def _current_observation(self) -> tuple[Any, Any] | None:
        current: tuple[Any, Any] | None = None

        def compare(revision, binding, records):
            nonlocal current
            scope = self._catalog(revision, records)
            with self._lock:
                if self._stop.is_set() or self._published_scope != scope:
                    return
                if self._snapshot["status"] != "available":
                    return
                observed = deepcopy(self._snapshot)
            if source_status(binding["source_root"], binding["source_identity"]) == "available":
                current = observed, records

        try:
            self._library.observe_source_references(self._project, compare)
        except LibraryError:
            return None
        return current

    @staticmethod
    def _catalog(revision, records):
        return revision, tuple((record["id"], record["revision"]) for record in records)

    def _result(self, status, revision, files):
        return {"source_id": self._project, "revision": revision, "status": status, "files": files}

    def _publish(self, status, revision, files):
        result = self._result(status, revision, files)
        with self._lock:
            if self._stop.is_set():
                return
            self._published_scope = self._scope
            current = self._snapshot
            if result != {key: current[key] for key in result}:
                self._snapshot = result | {"generation": current["generation"] + 1}

    def _clear(self):
        self._cache.clear()
        self._results.clear()
        self._offset = 0

    def _run(self):
        while not self._stop.is_set():
            try:
                self._library.observe_source_references(self._project, self._sample)
            except LibraryError as error:
                if error.code != "storage-busy":
                    self._scope = None
                    self._clear()
                    self._publish("unavailable", None, [])
            if self._stop.wait(self._interval):
                return

    def _sample(self, revision, binding, records):
        if self._stop.is_set():
            return
        scope = self._catalog(revision, records)
        if scope != self._scope:
            self._scope = scope
            self._clear()
        if not records:
            status = source_status(binding["source_root"], binding["source_identity"])
            self._publish(status, revision, [])
            return

        batch = records[self._offset:self._offset + MAX_FILE_CHECKS]
        report = check_references(
            binding["source_root"], [{"path": record["path"], "sha256": record["sha256"]} for record in batch],
            expected_identity=binding["source_identity"], cache=self._cache,
        )
        if report["status"] != "available":
            self._clear()
            self._publish(report["status"], revision, [])
            return

        for record, row in zip(batch, report["files"], strict=True):
            self._results[record["id"]] = {
                "reference_id": record["id"], "recorded_sha256": record["sha256"],
                **{key: row[key] for key in ("status", "sha256") if key in row},
            }
        self._offset += len(batch)
        if self._offset == len(records):
            self._offset = 0
        if len(self._results) < len(records):
            self._publish("checking", revision, [])
        else:
            self._publish("available", revision, [self._results[record["id"]] for record in records])
