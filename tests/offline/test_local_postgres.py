# SPDX-License-Identifier: Apache-2.0

import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

pytest.importorskip("fcntl")

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "local_postgres.py"
SPEC = importlib.util.spec_from_file_location("local_postgres", SCRIPT)
local_postgres = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(local_postgres)
pytestmark = pytest.mark.offline


def test_refuses_to_adopt_an_existing_data_directory(tmp_path):
    foreign = tmp_path / "foreign"
    foreign.mkdir(mode=0o700)
    data = foreign / "data"
    data.mkdir()
    (data / "original").write_text("preserve", encoding="ascii")

    with pytest.raises(local_postgres.TestClusterError, match="Refusing to adopt"):
        with local_postgres.session_lock(foreign):
            pytest.fail("The foreign directory must be rejected before acquiring a lock.")
    assert (data / "original").read_text(encoding="ascii") == "preserve"
    assert {entry.name for entry in foreign.iterdir()} == {"data"}


def test_mismatched_cluster_identity_is_rejected_before_opening_a_socket(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir(mode=0o700)
    (tmp_path / local_postgres.MARKER).write_text("12\n", encoding="ascii")
    cluster = local_postgres.Cluster(tmp_path, tmp_path)
    monkeypatch.setattr(cluster, "system_identifier", lambda: "34")

    with pytest.raises(local_postgres.TestClusterError, match="recorded test identity"):
        cluster.initialize()
    assert not hasattr(cluster, "socket")


@pytest.mark.parametrize("reply", ["other path|42|", "correct path|12|", "correct path|42|localhost"])
def test_stop_never_targets_an_unverified_server(tmp_path, monkeypatch, reply):
    cluster = local_postgres.Cluster(tmp_path, tmp_path)
    cluster.data = Path("correct path")
    cluster.identity = "42"
    monkeypatch.setattr(cluster, "psql", lambda _sql: reply)
    commands = []
    monkeypatch.setattr(cluster, "command", lambda *args: commands.append(args) or SimpleNamespace())
    with pytest.raises(local_postgres.TestClusterError, match="socket-only"):
        cluster.stop()
    assert commands == []


def test_child_receives_only_the_fixed_test_target(tmp_path, monkeypatch):
    for name in ("PGHOST", "PGOPTIONS", "RM_TEST_DSN", "RM_ADMIN_DSN", "RM_HUMAN_DSN", "RM_TRELLIN_HOME"):
        monkeypatch.setenv(name, "foreign")
    monkeypatch.setenv("RM_WORKBENCH_EVIDENCE_BENCHMARK", "1")
    cluster = local_postgres.Cluster(tmp_path, tmp_path)
    cluster.socket = tmp_path / "private socket"
    profile = tmp_path / "profile"
    environment = cluster.test_environment(profile)

    assert not {"PGHOST", "PGOPTIONS", "RM_ADMIN_DSN", "RM_HUMAN_DSN"} & environment.keys()
    assert environment["RM_WORKBENCH_EVIDENCE_BENCHMARK"] == "1"
    assert environment["XDG_CONFIG_HOME"] == str(profile / "config")
    assert environment["RM_TRELLIN_HOME"] == str(profile / "library")
    assert parse_qs(urlsplit(environment["RM_TEST_DSN"]).query)["host"] == [str(cluster.socket)]
    assert os.environ["RM_TEST_DSN"] == "foreign"
