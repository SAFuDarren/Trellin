"""Bounded human-role PostgreSQL Store pool for WorkbenchServer requests."""

from collections import deque
from contextlib import contextmanager, suppress
from dataclasses import dataclass
import os
import threading
import time

from research_multiplier.storage import paths
from research_multiplier.storage.postgres import DatabaseOperationError


_IDLE_TRANSACTION_STATUS = 0  # psycopg.pq.TransactionStatus.IDLE
DEFAULT_POOL_SIZE = 4
DEFAULT_IDLE_SECONDS = 60.0
DEFAULT_ACQUIRE_SECONDS = 10.0


@dataclass(frozen=True)
class _IdleStore:
    context: object
    store: object
    key: tuple
    returned_at: float


def _binding_key(workspace):
    workspace_id = paths.workspace_id(workspace)
    database_id = paths.database_id(workspace)
    dsn = os.environ.get("RM_HUMAN_DSN", "")
    if workspace_id is None or database_id is None or not dsn:
        return None
    return (workspace_id, database_id, dsn)


def _store_is_reusable(store, key):
    """Return True only when a Store is bound to key and holds one clean idle human connection."""
    if key is None:
        return False
    workspace_id, database_id, _dsn = key
    if not getattr(store, "strict", False):
        return False
    if getattr(store, "workspace_id", None) != workspace_id or getattr(store, "database", None) != database_id:
        return False
    connections = getattr(store, "connections", None)
    if not isinstance(connections, dict) or set(connections) != {"human"}:
        return False
    verified_roles = getattr(store, "verified_roles", None)
    if not isinstance(verified_roles, (set, frozenset)) or "human" not in verified_roles:
        return False
    connection = connections["human"]
    try:
        if getattr(connection, "closed", False) or getattr(connection, "broken", False):
            return False
        if not getattr(connection, "autocommit", False):
            return False
        info = getattr(connection, "info", None)
        if info is not None and int(getattr(info, "transaction_status", -1)) != _IDLE_TRANSACTION_STATUS:
            return False
    except Exception:
        return False
    return True


def _close_contexts(contexts):
    for context in contexts:
        with suppress(Exception):
            context.__exit__(None, None, None)


class HumanStorePool:
    """Reuse bounded human-role Store instances across WorkbenchServer read/write calls."""

    def __init__(
        self,
        factory,
        *,
        max_size=DEFAULT_POOL_SIZE,
        idle_timeout=DEFAULT_IDLE_SECONDS,
        acquire_timeout=DEFAULT_ACQUIRE_SECONDS,
        clock=time.monotonic,
    ):
        if max_size < 0:
            raise ValueError("Pool size must be non-negative.")
        self._factory = factory
        self._max_size = int(max_size)
        self._idle_timeout = float(idle_timeout)
        self._acquire_timeout = float(acquire_timeout)
        self._clock = clock
        self._condition = threading.Condition()
        self._idle = deque()
        self._active = 0
        self._closed = False

    def _prune_idle_locked(self, key, now):
        """Drop idle entries that expired, switched workspace/DSN, or are no longer clean."""
        kept = deque()
        discard = []
        while self._idle:
            entry = self._idle.popleft()
            expired = self._idle_timeout >= 0 and (now - entry.returned_at) > self._idle_timeout
            if key is not None and not expired and entry.key == key and _store_is_reusable(entry.store, key):
                kept.append(entry)
            else:
                discard.append(entry.context)
        self._idle = kept
        return discard

    @contextmanager
    def _checkout(self, workspace, *, fresh=False):
        if self._max_size == 0:
            with self._factory() as store:
                yield store, False
            return

        key = _binding_key(workspace)
        if key is None:
            with self._condition:
                discard = self._prune_idle_locked(None, self._clock())
            _close_contexts(discard)
            with self._factory() as store:
                yield store, False
            return

        deadline = self._clock() + self._acquire_timeout
        entry = None
        discard = []
        with self._condition:
            while not self._closed and self._active >= self._max_size:
                remaining = deadline - self._clock()
                if remaining <= 0:
                    raise DatabaseOperationError("human", "53300", "The workbench connection pool is busy.",
                                                 retryable=True)
                self._condition.wait(remaining)
            if self._closed:
                discard.extend(item.context for item in self._idle)
                self._idle.clear()
                closed = True
            else:
                closed = False
                discard.extend(self._prune_idle_locked(key, self._clock()))
                if not fresh and self._idle:
                    entry = self._idle.pop()
                self._active += 1
        _close_contexts(discard)
        if closed:
            raise DatabaseOperationError("human", "57P01", "The workbench server is closing.", retryable=False)

        if entry is None:
            try:
                context = self._factory()
                store = context.__enter__()
            except BaseException:
                with self._condition:
                    self._active -= 1
                    self._condition.notify()
                raise
            reused = False
        else:
            context, store, reused = entry.context, entry.store, True

        healthy = False
        try:
            yield store, reused
            healthy = True
        finally:
            to_close = []
            keep = False
            if healthy:
                try:
                    keep = _binding_key(workspace) == key and _store_is_reusable(store, key)
                except Exception:
                    keep = False
            with self._condition:
                self._active -= 1
                if keep and not self._closed:
                    now = self._clock()
                    to_close.extend(self._prune_idle_locked(key, now))
                    while len(self._idle) >= self._max_size:
                        to_close.append(self._idle.popleft().context)
                    self._idle.append(_IdleStore(context, store, key, now))
                else:
                    to_close.append(context)
                self._condition.notify()
            _close_contexts(to_close)

    def run(self, workspace, action, values, *, read_only=False):
        with paths.use_workspace(workspace, strict=True):
            for attempt in range(2):
                reused = False
                entered = False

                try:
                    with self._checkout(workspace, fresh=attempt > 0) as (store, reused):
                        def execute():
                            nonlocal entered
                            entered = True
                            return action(store, *values)

                        return store.transaction("human", execute, read_only=read_only)
                except DatabaseOperationError as error:
                    can_retry = attempt == 0 and reused and error.retryable and (read_only or not entered)
                    if not can_retry:
                        raise

    def close(self):
        with self._condition:
            self._closed = True
            to_close = [entry.context for entry in self._idle]
            self._idle.clear()
            self._condition.notify_all()
        _close_contexts(to_close)
