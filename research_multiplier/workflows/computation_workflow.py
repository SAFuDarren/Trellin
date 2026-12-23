"""Bridge reproducible public computations to exact checkers and review surfaces (#78)."""

import importlib
import json
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from research_multiplier.domain_packages import reproducible_computation as comp
from research_multiplier.storage.postgres import Store
from research_multiplier.workflows import formalization


def installed(store, *, role: str = "human") -> bool:
    return bool(
        store.query(role, "SELECT to_regclass('rm.computation_records') IS NOT NULL AS installed")[0]["installed"]
    )


def retired_hashes(store, role: str, archive: dict[str, Any]) -> list[str]:
    checks: list[tuple[str, str]] = [
        ("source", archive["input_sha256"]),
        ("verifier", archive["adapter"]["code_version"]),
    ]
    for dep in archive.get("dependencies", ()):
        if dep["kind"] in ("source", "verifier", "environment"):
            checks.append((dep["kind"], dep["sha256"]))
    retired = []
    for kind, digest in checks:
        rows = store.query(
            role,
            "SELECT 1 FROM rm.verification_input_retirements WHERE input_kind = %s AND sha256 = %s",
            kind,
            digest,
        )
        if rows:
            retired.append(f"{kind}:{digest}")
    return retired


def _record_payload(archive: dict[str, Any], *, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {
        "archive_sha256": archive["archive_sha256"],
        "parameters": archive["parameters"],
        "resource_limit": archive["resource_limit"],
        "precision": archive["precision"],
        "coverage": archive["coverage"],
        "seed": archive["seed"],
        "dependencies": archive["dependencies"],
        "elapsed_ms": archive["elapsed_ms"],
    }
    if "observed_value" in archive["result"]:
        body["observed_value"] = archive["result"]["observed_value"]
    if "claimed_value" in archive["result"]:
        body["claimed_value"] = archive["result"]["claimed_value"]
    if extra:
        body.update(extra)
    return body


def insert_record(
    store,
    role: str,
    *,
    claim_id: UUID | str,
    contract_sha256: str,
    archive: dict[str, Any],
    evidence_id: UUID | str | None = None,
    lean_check_id: UUID | str | None = None,
    verifier_name: str | None = None,
    verifier_version: str | None = None,
    checker_revision: str | None = None,
    reproducible: bool = True,
    record_id: UUID | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    adapter = archive["adapter"]
    return store.query(
        role,
        "SELECT rm.record_computation(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) AS rec",
        record_id or uuid4(),
        UUID(str(claim_id)),
        contract_sha256,
        UUID(str(evidence_id)) if evidence_id is not None else None,
        UUID(str(lean_check_id)) if lean_check_id is not None else None,
        archive["evidence_class"],
        adapter["domain"],
        adapter["name"],
        adapter["version"],
        adapter["code_version"],
        archive["scope_sha256"],
        archive["input_sha256"],
        archive["result_sha256"],
        archive["certificate_sha256"],
        verifier_name,
        verifier_version,
        checker_revision,
        reproducible,
        store.json(_record_payload(archive, extra=extra)),
    )[0]["rec"]


def submit_exact_computation(
    packet_id: UUID | str,
    archive_path: Path,
    output_dir: Path,
    *,
    retry: bool = False,
) -> dict[str, Any]:
    """Replay an exact computation archive, check scope, route to the independent checker, and persist provenance."""
    replayed = comp.replay_computation(archive_path, verify_exact=True)
    archive = comp.load_archive(archive_path)
    if archive["evidence_class"] != "exact_certificate":
        raise comp.ComputationError("Only exact_certificate computations can be submitted as exact evidence.")

    with Store() as store:
        status = formalization.read(store, "id", packet_id)
        if not status or not status["proof_ready"]:
            raise ValueError("The formalization packet must be confirmed before admitting computation evidence.")
        frozen_row = store.frozen(status["claim_id"])
        if frozen_row is None:
            raise ValueError("No frozen claim matches this formalization packet.")
        frozen_claim = json.loads(frozen_row["contract_bytes"])
        if retired := retired_hashes(store, "verifier", archive):
            raise comp.ComputationError(f"Computation depends on retired verification inputs: {', '.join(retired)}")
        checked_preview = comp.check_computation_certificate(archive, frozen_claim)

    witness = archive["result"]["witness"]
    production = importlib.import_module("research_multiplier.production")
    directory, outcome = production.run_formalized(
        packet_id,
        Path(output_dir),
        retry=retry,
        strategy="program",
        certificate=witness,
    )
    evidence_id = outcome["evidence_id"]
    with Store() as store:
        ev = store.query(
            "verifier",
            "SELECT verifier_name, verifier_version, code_revision FROM rm.evidence_foundation_status WHERE id = %s",
            UUID(str(evidence_id)),
        )[0]
        saved = insert_record(
            store,
            "verifier",
            claim_id=status["claim_id"],
            contract_sha256=frozen_row["contract_sha256"],
            archive=archive,
            evidence_id=evidence_id,
            verifier_name=ev["verifier_name"],
            verifier_version=ev["verifier_version"],
            checker_revision=ev["code_revision"],
            reproducible=replayed["reproducible"],
            extra={"checker_result": checked_preview},
        )
    return {
        "computation_id": saved["id"],
        "archive_computation_id": archive["computation_id"],
        "claim_id": str(status["claim_id"]),
        "evidence_id": evidence_id,
        "claim_status": outcome["claim_status"],
        "human_review": outcome["human_review"],
        "evidence_class": archive["evidence_class"],
        "reproducible": replayed["reproducible"],
        "verifier": {
            "verifier_name": ev["verifier_name"],
            "verifier_version": ev["verifier_version"],
            "checker_revision": ev["code_revision"],
        },
        "checker_result": checked_preview,
        "directory": str(directory),
        "record": saved,
    }


def record_observation(claim_id: UUID | str, archive_path: Path) -> dict[str, Any]:
    """Record a numeric observation or bounded search against a frozen claim without attaching exact evidence."""
    replayed = comp.replay_computation(archive_path, verify_exact=False)
    archive = comp.load_archive(archive_path)
    if archive["evidence_class"] == "exact_certificate":
        raise comp.ComputationError("Use submit_exact_computation for exact_certificate archives.")
    with Store() as store:
        frozen_row = store.frozen(claim_id)
        if frozen_row is None:
            raise ValueError("No frozen claim matches this observation.")
        saved = insert_record(
            store,
            "human",
            claim_id=claim_id,
            contract_sha256=frozen_row["contract_sha256"],
            archive=archive,
            reproducible=replayed["reproducible"],
        )
    return saved


def list_claim_computations(store, claim_id: UUID | str) -> list[dict[str, Any]]:
    if not installed(store):
        return []
    return list(store.query("human", "SELECT rm.read_claim_computations(%s) AS items", UUID(str(claim_id)))[0]["items"])


def evidence_computation(store, evidence_id: UUID | str) -> dict[str, Any] | None:
    if not installed(store):
        return None
    return store.query("human", "SELECT rm.read_evidence_computation(%s) AS item", UUID(str(evidence_id)))[0]["item"]
