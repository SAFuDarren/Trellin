# SPDX-License-Identifier: Apache-2.0
"""Native Lean 4.19 + PostgreSQL 18 + real HTTPS two-worker interruption & file-binding test (#452)."""

from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys
import time

import pytest

from research_multiplier.storage.migrate import upgrade
from research_multiplier.storage.postgres import Store
from research_multiplier.workbench.group_server import GroupAuthServer
from research_multiplier.workflows import (
    desktop_source,
    group_auth as ga,
    group_isolation as gi,
    group_runtimes as gr,
    group_worker_client as gwc,
)
from tests._native_db import disposable_database, project_logins


pytestmark = pytest.mark.lean


def _detect_lean() -> tuple[str, str]:
    lean_exe = shutil.which("lean")
    assert lean_exe, "Native lean executable must be on PATH for lean tests."
    proc = subprocess.run([lean_exe, "--version"], capture_output=True, text=True, check=True)
    line = (proc.stdout.strip().splitlines() or [""])[0]
    m = re.search(r"version\s+([0-9]+\.[0-9]+\.[0-9]+)", line)
    assert m, f"Unexpected lean --version output: {line!r}"
    return lean_exe, m.group(1)


def _generate_localhost_tls(tmp_path: Path) -> tuple[Path, ssl.SSLContext]:
    cfg = tmp_path / "openssl.cnf"
    cert = tmp_path / "server.crt"
    key = tmp_path / "server.key"
    cfg.write_text(
        "[req]\n"
        "distinguished_name = dn\n"
        "x509_extensions = v3_ext\n"
        "prompt = no\n"
        "[dn]\n"
        "CN = 127.0.0.1\n"
        "[v3_ext]\n"
        "basicConstraints = CA:TRUE\n"
        "keyUsage = digitalSignature, keyEncipherment, keyCertSign\n"
        "extendedKeyUsage = serverAuth\n"
        "subjectAltName = IP:127.0.0.1\n",
        encoding="utf-8",
    )
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-days",
            "1",
            "-config",
            str(cfg),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(certfile=str(cert), keyfile=str(key))
    return cert, ctx


def test_native_lean_two_workers_https_kill_recovery_and_bound_file_receipt(tmp_path, monkeypatch):
    lean_exe, lean_version = _detect_lean()
    cert_file, server_tls = _generate_localhost_tls(tmp_path)

    with disposable_database() as dsn:
        upgrade(dsn)
        with project_logins(dsn) as logins:
            for name in tuple(os.environ):
                if name.startswith(("RM_", "RESEARCH_MULTIPLIER_")):
                    monkeypatch.delenv(name)
            for name, value in logins.items():
                monkeypatch.setenv(name, value)
            monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

            with Store() as store:
                boot = ga.bootstrap_workspace(
                    store,
                    owner_email="lean-owner@rt.test",
                    owner_display_name="Lean Owner",
                    org_slug="lean-rt-org",
                    org_name="Lean Runtime Lab",
                    workspace_slug="lean-rt-ws",
                    workspace_title="Lean Remote Workspace",
                )
                ws_id = boot["workspace"]["id"]
                code = ga.request_email_code(store, email="lean-owner@rt.test")["code"]
                owner_tok = ga.verify_email_code_signin(
                    store, email="lean-owner@rt.test", code=code, workspace_id=ws_id
                )["session_token"]

                claim = gi.create_claim(
                    store,
                    session_token=owner_tok,
                    workspace_id=ws_id,
                    title="Nat Addition Commutativity Base",
                    domain="lean-core",
                    statement="theorem zero_add_eq (n : Nat) : 0 + n = n := Nat.zero_add n",
                )
                work = gi.create_work_item(
                    store,
                    session_token=owner_tok,
                    workspace_id=ws_id,
                    claim_id=claim["id"],
                    title="Verify bound Lean lemma via remote native worker",
                    question="Does native Lean verify the approved file?",
                    deliverable="Native Lean kernel verification receipt",
                )

                # User file binding containing approved .lean file + unapproved private sibling file.
                bound_dir = tmp_path / "user-lean-project"
                bound_dir.mkdir()
                lean_file = bound_dir / "BoundTheorem.lean"
                lean_code = "theorem zero_add_eq (n : Nat) : 0 + n = n := Nat.zero_add n\n"
                lean_file.write_text(lean_code, encoding="utf-8")
                (bound_dir / "PrivateScratch.txt").write_text("DO NOT SHARE", encoding="utf-8")
                dir_ident = desktop_source.source_identity(bound_dir)
                assert dir_ident is not None
                lean_sha = sha256(lean_code.encode("utf-8")).hexdigest()

                task = gr.create_runtime_task_from_file_binding(
                    store,
                    session_token=owner_tok,
                    workspace_id=ws_id,
                    work_item_id=work["id"],
                    claim_id=claim["id"],
                    source_root=bound_dir,
                    expected_identity=dir_ident,
                    selected_files=[{"path": "BoundTheorem.lean", "sha256": lean_sha}],
                    task_kind="lean_verify",
                    required_capabilities={
                        "domain": "lean-core",
                        "lean_version": lean_version,
                        "plugins": ["lean-core"],
                    },
                    max_attempts=2,
                    lease_seconds=2,
                )

                p1 = gr.create_runtime_pairing(
                    store, session_token=owner_tok, workspace_id=ws_id, label="Native Lean Worker 1"
                )
                p2 = gr.create_runtime_pairing(
                    store, session_token=owner_tok, workspace_id=ws_id, label="Native Lean Worker 2"
                )

            with GroupAuthServer(ssl_context=server_tls) as server:
                # 1. Start native subprocess Worker 1 that pairs, leases gen 1, prints READY, and sleeps -> KILL IT!
                w1_script = tmp_path / "worker1_killable.py"
                w1_script.write_text(
                    "import json, sys, time\n"
                    "from research_multiplier.workflows.group_worker_client import GroupWorkerClient\n"
                    "client = GroupWorkerClient(sys.argv[1], ca_file=sys.argv[2])\n"
                    "client.pair(pairing_token=sys.argv[3], capabilities=json.loads(sys.argv[4]))\n"
                    "leased = client.lease()\n"
                    "assert leased['leased'] is True\n"
                    "print('LEASED:' + leased['attempt']['id'], flush=True)\n"
                    "time.sleep(60)\n",
                    encoding="utf-8",
                )
                caps_json = json.dumps(
                    {"domains": ["lean-core"], "lean_version": lean_version, "plugins": ["lean-core"]}
                )
                repo_root = str(Path(__file__).resolve().parents[2])
                sub_env = {**os.environ, "PYTHONPATH": repo_root}
                proc1 = subprocess.Popen(
                    [sys.executable, str(w1_script), server.base_url, str(cert_file), p1["pairing_token"], caps_json],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    env=sub_env,
                )
                try:
                    assert proc1.stdout is not None
                    line = proc1.stdout.readline().strip()
                    assert line.startswith("LEASED:"), (
                        f"Worker 1 failed to lease: {proc1.stderr.read() if proc1.stderr else ''}"
                    )
                    # Hard-kill Worker 1 immediately after it holds lease generation 1!
                    proc1.kill()
                    proc1.wait(timeout=5)
                finally:
                    if proc1.poll() is None:
                        proc1.kill()
                        proc1.wait(timeout=5)

                # Wait for lease_seconds=2 to expire so retry policy reclaims attempt 1.
                time.sleep(2.2)

                # 2. Launch native CLI Worker 2 (`python -m research_multiplier worker connect --once`) over HTTPS!
                proc2 = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "research_multiplier",
                        "worker",
                        "connect",
                        "--server",
                        server.base_url,
                        "--pairing-token",
                        p2["pairing_token"],
                        "--ca-file",
                        str(cert_file),
                        "--capabilities-json",
                        caps_json,
                        "--heartbeat-seconds",
                        "1",
                        "--lean-bin",
                        lean_exe,
                        "--once",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=45,
                    env=sub_env,
                    check=False,
                )
                assert proc2.returncode == 0, f"Worker 2 CLI failed: {proc2.stderr}\n{proc2.stdout}"
                cli_out = json.loads(proc2.stdout)
                assert cli_out["paired"] is True and cli_out["completed_count"] == 1
                outcome = cli_out["outcomes"][0]
                assert outcome["attempt"]["lease_generation"] == 2
                receipt = outcome["completed"]["receipt"]
                assert receipt["domain"] == "lean-core"
                assert receipt["lean_version"] == lean_version
                assert receipt["verified"] is True
                assert receipt["input_sha256"] == task["input_sha256"]
                assert len(receipt["receipt_sha256"]) == 64

            # 3. Verify persisted state: attempt 1 expired, attempt 2 completed once, workbench shows both runtimes.
            with Store() as store:
                task_after = gr.get_runtime_task(store, session_token=owner_tok, workspace_id=ws_id, task_id=task["id"])
                assert task_after["status"] == "completed"
                assert task_after["work_item_id"] == work["id"]
                assert task_after["result_receipt"]["verified"] is True
                assert [(a["lease_generation"], a["status"]) for a in task_after["attempts"]] == [
                    (1, "expired"),
                    (2, "completed"),
                ]
                runtimes = gr.list_workspace_runtimes(store, session_token=owner_tok, workspace_id=ws_id)
                assert len(runtimes) == 2
                assert all(r["owner_email"] == "lean-owner@rt.test" and r["last_heartbeat_at"] for r in runtimes)
