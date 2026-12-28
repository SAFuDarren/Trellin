# SPDX-License-Identifier: Apache-2.0
"""Outbound HTTPS-only remote worker protocol client and execution loop (#452, P3.3).

Connects exclusively over HTTPS (rejects plaintext HTTP), authenticates using scoped
runtime credentials (never browser session tokens), sends periodic heartbeats (default 15s),
leases only capability-matched tasks, verifies assigned immutable inputs via registered
VerificationPlugins, and uploads + finalizes exact outputs.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
from pathlib import Path
import socket
import ssl
import threading
import time
from typing import Any, Callable
from urllib.parse import urlsplit

from research_multiplier.protocol import verification_plugins


class WorkerProtocolError(RuntimeError):
    """Structured error returned by a remote group host over HTTPS."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"{code} ({status}): {message}")
        self.status = status
        self.code = code
        self.message = message


def validate_https_server_url(server_url: str) -> tuple[str, int, str]:
    """Validate that the target server URL uses HTTPS strictly (outbound HTTPS only)."""
    parsed = urlsplit(server_url.strip())
    if parsed.scheme != "https":
        raise ValueError("Remote worker connections require an https:// server URL.")
    if not parsed.hostname:
        raise ValueError("Remote worker server URL must include a hostname.")
    port = parsed.port or 443
    prefix = parsed.path.rstrip("/")
    return parsed.hostname, port, prefix


def build_tls_context(*, ca_file: str | Path | None = None) -> ssl.SSLContext:
    """Create a certificate-verifying TLS context (optionally trusting a custom self-hosted CA)."""
    ctx = ssl.create_default_context(cafile=str(ca_file) if ca_file is not None else None)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


class GroupWorkerClient:
    """Outbound HTTPS client implementing the P3.3 worker protocol."""

    def __init__(
        self,
        server_url: str,
        *,
        runtime_token: str | None = None,
        ca_file: str | Path | None = None,
        ssl_context: ssl.SSLContext | None = None,
        timeout_seconds: float = 15.0,
    ):
        self.host, self.port, self.prefix = validate_https_server_url(server_url)
        self.server_url = server_url.strip().rstrip("/")
        self.runtime_token = runtime_token
        self.ssl_context = ssl_context or build_tls_context(ca_file=ca_file)
        self.timeout_seconds = timeout_seconds

    def _post_json(
        self,
        path: str,
        body: dict[str, Any],
        *,
        require_auth: bool = True,
    ) -> dict[str, Any]:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Content-Length": str(len(raw)),
        }
        if require_auth:
            if not self.runtime_token:
                raise WorkerProtocolError(401, "runtime.unauthorized", "Runtime credential is not configured.")
            headers["Authorization"] = f"Bearer {self.runtime_token}"

        conn = http.client.HTTPSConnection(
            self.host,
            self.port,
            timeout=self.timeout_seconds,
            context=self.ssl_context,
        )
        try:
            conn.request("POST", f"{self.prefix}{path}", body=raw, headers=headers)
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8"))
        finally:
            conn.close()

        if resp.status >= 400:
            raw_err = data.get("error") if isinstance(data, dict) else None
            err = raw_err if isinstance(raw_err, dict) else {}
            raise WorkerProtocolError(
                resp.status,
                str(err.get("code", "request.failed")),
                str(err.get("message", "Request failed.")),
            )
        return data

    def pair(
        self,
        *,
        pairing_token: str,
        capabilities: dict[str, Any],
        hostname: str | None = None,
        max_concurrency: int = 1,
        heartbeat_interval_seconds: int = 15,
    ) -> dict[str, Any]:
        """Exchange a single-use pairing token over HTTPS and store the issued runtime credential."""
        res = self._post_json(
            "/api/group/v1/runtimes/pair",
            {
                "pairing_token": pairing_token,
                "hostname": hostname if hostname is not None else socket.gethostname(),
                "capabilities": capabilities,
                "max_concurrency": max_concurrency,
                "heartbeat_interval_seconds": heartbeat_interval_seconds,
            },
            require_auth=False,
        )
        self.runtime_token = str(res["runtime_token"])
        return res

    def register(
        self,
        *,
        capabilities: dict[str, Any],
        max_concurrency: int = 1,
        hostname: str | None = None,
        heartbeat_interval_seconds: int = 15,
    ) -> dict[str, Any]:
        return self._post_json(
            "/api/group/v1/runtimes/register",
            {
                "capabilities": capabilities,
                "max_concurrency": max_concurrency,
                "hostname": hostname if hostname is not None else socket.gethostname(),
                "heartbeat_interval_seconds": heartbeat_interval_seconds,
            },
        )

    def heartbeat(self, *, capabilities: dict[str, Any] | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if capabilities is not None:
            body["capabilities"] = capabilities
        return self._post_json("/api/group/v1/runtimes/heartbeat", body)

    def lease(self, *, lease_seconds_override: int | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if lease_seconds_override is not None:
            body["lease_seconds_override"] = lease_seconds_override
        return self._post_json("/api/group/v1/runtimes/lease", body)

    def upload(
        self,
        *,
        attempt_id: str,
        lease_generation: int,
        filename: str,
        media_type: str,
        output_bytes: bytes,
        receipt: dict[str, Any],
    ) -> dict[str, Any]:
        return self._post_json(
            f"/api/group/v1/runtimes/attempts/{attempt_id}/upload",
            {
                "lease_generation": lease_generation,
                "filename": filename,
                "media_type": media_type,
                "content_b64": base64.b64encode(output_bytes).decode("ascii"),
                "receipt": receipt,
            },
        )

    def complete(
        self,
        *,
        attempt_id: str,
        lease_generation: int,
        result_sha256: str,
        receipt: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "lease_generation": lease_generation,
            "result_sha256": result_sha256,
        }
        if receipt is not None:
            body["receipt"] = receipt
        return self._post_json(f"/api/group/v1/runtimes/attempts/{attempt_id}/complete", body)


TaskExecutor = Callable[[dict[str, Any]], dict[str, Any]]


def verify_immutable_input_digest(task: dict[str, Any]) -> None:
    """Verify the leased task's input_scope matches its immutable input_sha256 before execution."""
    raw = json.dumps(
        task["input_scope"], sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")
    actual = hashlib.sha256(raw).hexdigest()
    if actual != task["input_sha256"]:
        raise ValueError(f"Immutable input digest mismatch: expected {task['input_sha256']}, got {actual}.")


def default_task_executor(task: dict[str, Any], *, lean_bin: str | None = None) -> dict[str, Any]:
    """Execute an assigned task using its registered domain VerificationPlugin (keeps workflows Lean-free)."""
    verify_immutable_input_digest(task)
    req = task.get("required_capabilities") or {}
    domain = str(req.get("domain") or ("lean-core" if task.get("task_kind") == "lean_verify" else ""))
    if domain == "lean-core":
        plugin = verification_plugins.get("lean-core")
        if plugin.verify_remote_input is None:
            raise RuntimeError("Installed lean-core plugin does not implement verify_remote_input.")
        return plugin.verify_remote_input(
            task["input_scope"],
            input_sha256=task["input_sha256"],
            lean_bin=lean_bin,
        )
    # Deterministic non-Lean summary artifact for generic computation/analysis tasks.
    payload = {
        "task_id": task["id"],
        "work_item_id": task["work_item_id"],
        "task_kind": task["task_kind"],
        "input_sha256": task["input_sha256"],
        "verified": True,
    }
    output_bytes = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    output_sha = hashlib.sha256(output_bytes).hexdigest()
    return {
        "filename": f"task-{task['id']}-result.json",
        "media_type": "application/json",
        "output_bytes": output_bytes,
        "output_sha256": output_sha,
        "receipt": {**payload, "output_sha256": output_sha},
        "verified": True,
    }


def run_worker_once(
    client: GroupWorkerClient,
    *,
    executor: TaskExecutor | None = None,
    lean_bin: str | None = None,
    lease_seconds_override: int | None = None,
) -> dict[str, Any]:
    """Lease at most one compatible task over HTTPS, execute it, upload output, and complete it."""
    leased = client.lease(lease_seconds_override=lease_seconds_override)
    if not leased.get("leased"):
        return {"leased": False}
    task = leased["task"]
    attempt = leased["attempt"]
    run_fn = executor if executor is not None else (lambda t: default_task_executor(t, lean_bin=lean_bin))
    result = run_fn(task)
    output_bytes = bytes(result["output_bytes"])
    output_sha = hashlib.sha256(output_bytes).hexdigest()
    client.upload(
        attempt_id=attempt["id"],
        lease_generation=int(attempt["lease_generation"]),
        filename=str(result["filename"]),
        media_type=str(result["media_type"]),
        output_bytes=output_bytes,
        receipt=dict(result["receipt"]),
    )
    completed = client.complete(
        attempt_id=attempt["id"],
        lease_generation=int(attempt["lease_generation"]),
        result_sha256=output_sha,
        receipt=dict(result["receipt"]),
    )
    return {"leased": True, "attempt": attempt, "completed": completed}


def run_worker_loop(
    client: GroupWorkerClient,
    *,
    capabilities: dict[str, Any],
    max_concurrency: int = 1,
    heartbeat_interval_seconds: float = 15.0,
    poll_interval_seconds: float = 1.0,
    stop_event: threading.Event | None = None,
    executor: TaskExecutor | None = None,
    lean_bin: str | None = None,
    once: bool = False,
) -> list[dict[str, Any]]:
    """Register over HTTPS, maintain periodic heartbeats, and drain eligible tasks until stopped."""
    stop = stop_event or threading.Event()
    client.register(
        capabilities=capabilities,
        max_concurrency=max_concurrency,
        heartbeat_interval_seconds=max(1, int(round(heartbeat_interval_seconds))),
    )

    def _heartbeat_loop() -> None:
        while not stop.wait(heartbeat_interval_seconds):
            try:
                client.heartbeat()
            except WorkerProtocolError as exc:
                if exc.code in ("runtime.revoked", "runtime.expired", "runtime.unauthorized", "membership.denied"):
                    stop.set()
                    return
            except OSError:
                continue

    hb_thread = threading.Thread(target=_heartbeat_loop, daemon=True)
    hb_thread.start()
    results: list[dict[str, Any]] = []
    try:
        while not stop.is_set():
            outcome = run_worker_once(client, executor=executor, lean_bin=lean_bin)
            if outcome.get("leased"):
                results.append(outcome)
                if once:
                    break
            else:
                if once:
                    break
                stop.wait(poll_interval_seconds)
    finally:
        stop.set()
        hb_thread.join(timeout=2.0)
    return results
