# SPDX-License-Identifier: Apache-2.0
"""Run one local test session against a dedicated, reusable PostgreSQL cluster."""

from __future__ import annotations

import argparse
import fcntl
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlencode

ADMIN = "postgres"
PORT = "5432"
MARKER = "trellin-test-cluster"
RESET_CATALOG = r"""
SELECT format('DROP DATABASE %I WITH (FORCE)', datname)
FROM pg_database WHERE datname NOT IN ('postgres', 'template0', 'template1')
\gexec
SELECT format('DROP ROLE %I', rolname)
FROM pg_roles WHERE rolname <> current_user AND left(rolname, 3) <> 'pg_'
\gexec
"""


class TestClusterError(Exception):
    """A local test cluster could not be verified or recovered safely."""


class InterruptedSession(Exception):
    """A termination signal requested that the session stop."""


def private_directory(path: Path) -> None:
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise TestClusterError(f"Expected a private directory owned by the current user: {path}")


@contextmanager
def session_lock(root: Path):
    root.mkdir(mode=0o700, exist_ok=True)
    private_directory(root)
    lock_path = root / "session.lock"
    entries = {entry.name for entry in root.iterdir()}
    if entries and not entries & {MARKER, lock_path.name}:
        raise TestClusterError("Refusing to adopt a nonempty directory as a test cluster.")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "rb") as lock:
        if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
            raise TestClusterError("The session lock must be a regular file.")
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield lock.fileno()


class Cluster:
    def __init__(self, root: Path, binaries: Path):
        self.root = root
        self.data = root / "data"
        self.binaries = binaries
        # The supplied command can select test fixtures, but inherits no project bindings.
        test_options = {"RM_TEST_LEAN_PROJECT", "RM_WORKBENCH_EVIDENCE_BENCHMARK"}
        self.environment = {
            name: value for name, value in os.environ.items()
            if not name.startswith(("PG", "RM_")) or name in test_options
        }
        self.environment.update(LC_ALL="C", PGCONNECT_TIMEOUT="5")
        for key in ("NO_PROXY", "no_proxy"):
            self.environment[key] = ",".join(filter(None, (self.environment.get(key), "127.0.0.1", "localhost")))

    def command(self, name: str, *args, input_text=None, statuses=(0,)):
        result = subprocess.run(
            [self.binaries / name, *args], input=input_text, capture_output=True, text=True, check=False,
            env=self.environment, timeout=70,
        )
        if result.returncode not in statuses:
            raise TestClusterError(f"{name} failed (status {result.returncode}).")
        return result

    def system_identifier(self) -> str:
        output = self.command("pg_controldata", self.data).stdout
        match = re.search(r"^Database system identifier:\s+([0-9]+)$", output, re.MULTILINE)
        if not match:
            raise TestClusterError("Could not read the dedicated cluster's identity.")
        return match[1]

    def initialize(self) -> None:
        marker = self.root / MARKER
        if not marker.exists() and not marker.is_symlink():
            if {entry.name for entry in self.root.iterdir()} != {"session.lock"}:
                raise TestClusterError("Refusing to adopt a nonempty directory as a test cluster.")
            with tempfile.TemporaryDirectory(dir=self.root, prefix="init-") as staging:
                target = Path(staging) / "data"
                self.command("initdb", "--pgdata", target, "--locale=C", "--encoding=UTF8",
                             "--auth-local=trust", "--auth-host=reject", "--username", ADMIN)
                target.rename(self.data)
            marker.write_text(self.system_identifier() + "\n", encoding="ascii")
        private_directory(self.data)
        if not stat.S_ISREG(marker.lstat().st_mode):
            raise TestClusterError("The test identity must be a regular file.")
        self.identity = self.system_identifier()
        if marker.read_text(encoding="ascii").strip() != self.identity:
            raise TestClusterError("This cluster does not match its recorded test identity.")
        # Socket filenames need a short absolute path on macOS. Only runtime files go here.
        self.socket = Path("/tmp") / f"trellin-pg-{os.getuid()}-{self.identity}"
        self.socket.mkdir(mode=0o700, exist_ok=True)
        private_directory(self.socket)

    def psql(self, sql: str) -> str:
        return self.command(
            "psql", "-X", "-w", "-Atq", "-v", "ON_ERROR_STOP=1", "-h", self.socket, "-p", PORT,
            "-U", ADMIN, "-d", "postgres", input_text=sql + "\n",
        ).stdout.strip()

    def verify_server(self) -> None:
        actual = self.psql(
            "SELECT current_setting('data_directory'), system_identifier, "
            "current_setting('listen_addresses') FROM pg_control_system();"
        )
        if actual != f"{self.data}|{self.identity}|":
            raise TestClusterError("The current server is not the dedicated socket-only test cluster.")

    def running(self) -> bool:
        return self.command("pg_ctl", "-D", self.data, "status", statuses=(0, 3)).returncode == 0

    def stop(self) -> None:
        self.verify_server()
        self.command("pg_ctl", "-D", self.data, "-m", "fast", "-w", "-t", "25", "stop")

    def start(self) -> None:
        log = self.root / "postgres.log"
        log.unlink(missing_ok=True)
        options = ["-c", "listen_addresses=", "-c", f"unix_socket_directories={self.socket}",
                   "-c", "unix_socket_permissions=0700", "-p", PORT,
                   "-c", "shared_memory_type=mmap", "-c", "dynamic_shared_memory_type=posix",
                   "-c", "log_min_error_statement=panic"]
        try:
            self.command("pg_ctl", "-D", self.data, "-l", log, "-o", shlex.join(options), "-w", "-t", "35", "start")
        except TestClusterError as error:
            raise TestClusterError(f"Could not start test PostgreSQL. See {log}.") from error

    def test_environment(self, folder: Path) -> dict[str, str]:
        return {
            **self.environment,
            "RM_TEST_DSN": f"postgresql://{ADMIN}@/postgres?" + urlencode({"host": self.socket, "port": PORT}),
            "RM_TRELLIN_HOME": str(folder / "library"),
            "XDG_CONFIG_HOME": str(folder / "config"),
            "RM_DESKTOP_PG_SOCKET": str(self.socket),
            "RM_DESKTOP_PG_PORT": PORT,
        }

    def run(self, args: list[str], lock: int) -> int:
        self.initialize()
        # Recover an interrupted session only after the inherited lock has been released.
        if self.running():
            self.stop()
        try:
            self.start()
            self.verify_server()
            self.psql(RESET_CATALOG)
            if self.psql("SELECT 1 FROM pg_available_extensions WHERE name = 'vector';") != "1":
                raise TestClusterError("Install pgvector for the selected PostgreSQL binaries.")
            # A previous forced interruption may have left an isolated profile beside the socket.
            with tempfile.TemporaryDirectory(prefix="profile-", dir=self.socket) as folder:
                try:
                    return run_child(args, self.test_environment(Path(folder)), lock)
                finally:
                    self.psql(RESET_CATALOG)
        finally:
            if self.running():
                self.stop()
            if (self.socket / ".s.PGSQL.5432").exists():
                raise TestClusterError("The test socket is still present after shutdown.")
            # This directory is private, named by the verified cluster, and used only for this utility.
            shutil.rmtree(self.socket)


def run_child(args: list[str], env: dict[str, str], lock: int) -> int:
    with subprocess.Popen(args, env=env, pass_fds=(lock,), start_new_session=True) as child:
        try:
            status = child.wait()
            return status if status >= 0 else 128 - status
        except BaseException:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait()
            raise


def terminate(signum, _frame):
    raise InterruptedSession(signum)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", required=True, type=Path, help="Dedicated private directory outside the checkout")
    parser.add_argument("--pg-bin", required=True, type=Path, help="Path to PostgreSQL binaries with pgvector installed")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    options = parser.parse_args()
    args = options.command[1:] if options.command[:1] == ["--"] else options.command
    if not args:
        parser.error("supply a test command after --")
    root = options.state_dir.expanduser()
    root = root.parent.resolve() / root.name
    os.umask(0o077)
    signal.signal(signal.SIGTERM, terminate)
    try:
        with session_lock(root) as fd:
            return Cluster(root, options.pg_bin.expanduser().resolve()).run(args, fd)
    except KeyboardInterrupt:
        return 130
    except InterruptedSession as error:
        return 128 + error.args[0]
    except (TestClusterError, OSError, subprocess.TimeoutExpired, UnicodeError) as error:
        print(f"Local test PostgreSQL: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
