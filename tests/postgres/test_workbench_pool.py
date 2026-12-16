# SPDX-License-Identifier: Apache-2.0
"""Verify bounded PostgreSQL Store pooling, isolation, recovery, and shutdown in WorkbenchServer."""

from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
import os
import threading
import time

import pytest

from research_multiplier.storage import paths
from research_multiplier.storage.postgres import Store, bind_workspace
from research_multiplier.workbench.server import WorkbenchServer
from tests._native_db import disposable_project_logins


pytestmark = pytest.mark.postgres


def _backend_pid(store):
    return store.query("human", "SELECT pg_backend_pid() AS pid")[0]["pid"]


def _count_human_sessions(dsn):
    import psycopg

    with psycopg.connect(dsn, autocommit=True) as conn:
        return conn.execute("""
            SELECT count(*) FROM pg_stat_activity
            WHERE datname = current_database()
              AND usename = current_user
              AND pid <> pg_backend_pid()
        """).fetchone()[0]


def _wait_zero_sessions(dsn, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        count = _count_human_sessions(dsn)
        if count == 0:
            return 0
        time.sleep(0.05)
    return _count_human_sessions(dsn)


@pytest.fixture
def bound_project(tmp_path, monkeypatch):
    with disposable_project_logins(revision="head") as logins:
        for name in tuple(os.environ):
            if name.startswith("RM_") and name != "RM_WORKBENCH_APP_DIR":
                monkeypatch.delenv(name)
        for name, value in logins.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
        workspace = paths.initialize_workspace(tmp_path / "project")
        with paths.use_workspace(workspace, strict=True):
            bind_workspace(workspace)
        yield workspace, logins


def test_bounded_pool_reuse_isolation_rollback_reconnect_and_shutdown(bound_project):
    workspace, logins = bound_project
    human_dsn = logins["RM_HUMAN_DSN"]

    with WorkbenchServer(workspace, port=0, pool_size=3) as server:
        # 1. Sequential read/write reuse the same warm backend and keep exact transaction modes.
        def inspect_tx(store):
            row = store.query(
                "human",
                "SELECT pg_backend_pid() AS pid, "
                "current_setting('transaction_isolation') AS iso, "
                "current_setting('transaction_read_only') AS ro",
            )[0]
            return row["pid"], row["iso"], row["ro"]

        read_pid, read_iso, read_ro = server.read(inspect_tx)
        write_pid, _write_iso, write_ro = server.write(inspect_tx)
        assert read_pid == write_pid
        assert read_iso == "repeatable read" and read_ro == "on"
        assert write_ro == "off"

        # 2. Concurrent burst stays bounded to pool_size backends.
        def concurrent_read(store):
            row = store.query(
                "human",
                "SELECT pg_backend_pid() AS pid, current_setting('transaction_read_only') AS ro, pg_sleep(0.02)",
            )[0]
            assert row["ro"] == "on"
            return row["pid"]

        with ThreadPoolExecutor(max_workers=12) as executor:
            pids = list(executor.map(lambda _: server.read(concurrent_read), range(18)))
        assert 1 <= len(set(pids)) <= 3

        # 3. SSE open_store() uses a dedicated connection never shared with pooled requests.
        with server.open_store() as sse_store:
            with sse_store.listen_workspace_events():
                sse_pid = _backend_pid(sse_store)
                pooled_pid = server.read(_backend_pid)
                assert sse_pid != pooled_pid
        assert server.read(_backend_pid) != sse_pid

        # 4. Error inside write() rolls back cleanly and discards that backend PID.
        before_err_pid = server.read(_backend_pid)

        def fail_write(store):
            store.query("human", "SELECT set_config('application_name', 'dirty-uncommitted', true)")
            raise RuntimeError("abort-write")

        with pytest.raises(RuntimeError, match="abort-write"):
            server.write(fail_write)

        after_err_pid, app_name = server.read(
            lambda store: (
                _backend_pid(store),
                store.query("human", "SELECT current_setting('application_name') AS name")[0]["name"],
            )
        )
        assert after_err_pid != before_err_pid
        assert app_name != "dirty-uncommitted"

        # 5. Terminating an idle pooled backend recovers transparently on read() and write().
        with WorkbenchServer(workspace, port=0, pool_size=1) as single_server:
            victim_pid = single_server.read(_backend_pid)
            import psycopg

            with psycopg.connect(human_dsn, autocommit=True) as admin_conn:
                admin_conn.execute("SELECT pg_terminate_backend(%s)", (victim_pid,))
            recovered_read_pid = single_server.read(_backend_pid)
            assert recovered_read_pid != victim_pid

            with psycopg.connect(human_dsn, autocommit=True) as admin_conn:
                admin_conn.execute("SELECT pg_terminate_backend(%s)", (recovered_read_pid,))
            recovered_write_pid = single_server.write(_backend_pid)
            assert recovered_write_pid != recovered_read_pid

    # 6. Zero leaked human sessions remain in pg_stat_activity after server_close().
    assert _wait_zero_sessions(human_dsn) == 0


def test_http_reads_reuse_bounded_pool_and_respect_workspace_isolation(bound_project, tmp_path, monkeypatch):
    workspace, logins = bound_project
    human_dsn = logins["RM_HUMAN_DSN"]

    with WorkbenchServer(workspace, port=0, pool_size=2) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            def fetch_claims(_index):
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
                try:
                    conn.request("GET", "/api/claims", headers={"X-RM-Session": server.session})
                    response = conn.getresponse()
                    payload = json.loads(response.read())
                    assert response.status == 200
                    return payload
                finally:
                    conn.close()

            with ThreadPoolExecutor(max_workers=8) as executor:
                results = list(executor.map(fetch_claims, range(12)))
            assert len(results) == 12
            assert _count_human_sessions(human_dsn) <= 2

            # Changing RM_HUMAN_DSN to an invalid DSN immediately invalidates idle pooled stores.
            warm_pid = server.read(_backend_pid)
            monkeypatch.setenv("RM_HUMAN_DSN", "")
            with pytest.raises(ValueError, match="RM_HUMAN_DSN"):
                server.read(_backend_pid)
            monkeypatch.setenv("RM_HUMAN_DSN", human_dsn)
            reopened_pid = server.read(_backend_pid)
            assert reopened_pid != warm_pid
        finally:
            server.shutdown()
            thread.join(timeout=5)

    assert _wait_zero_sessions(human_dsn) == 0
