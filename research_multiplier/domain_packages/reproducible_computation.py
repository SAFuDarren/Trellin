"""Reproducible public computation runner, immutable archives, and exact certificate bridge (#78)."""

from copy import deepcopy
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import inspect
import itertools
import json
from pathlib import Path
import random
from time import monotonic
from typing import Any, Callable
from uuid import uuid4

from research_multiplier.domain_packages import production_domains
from research_multiplier.protocol.serialization import fingerprint, json_text


FORMAT_VERSION = 1
EVIDENCE_CLASSES = ("exact_certificate", "numeric_observation", "bounded_search")
CHSH_ASSIGNMENTS = tuple(itertools.product((1, -1), repeat=4))


class ComputationError(ValueError):
    """Raised when a computation scope, resource limit, replay, or certificate check fails."""


@dataclass(frozen=True)
class ComputationAdapter:
    name: str
    version: str
    domain: str
    evidence_class: str
    run: Callable[[dict[str, Any], dict[str, Any], dict[str, Any], int | None], dict[str, Any]]
    sources: tuple[Any, ...] = ()

    @property
    def code_version(self) -> str:
        targets = self.sources or (self.run,)
        digest = hashlib.sha256()
        for target in targets:
            path = inspect.getsourcefile(target)
            if path is not None:
                data = Path(path).read_bytes()
                digest.update(Path(path).name.encode("utf-8"))
                digest.update(b"\0")
                digest.update(data)
                digest.update(b"\0")
            else:
                digest.update(inspect.getsource(target).encode("utf-8"))
                digest.update(b"\0")
        return digest.hexdigest()


def chsh_lp_spec(*, target_value: int | str = 2) -> dict[str, Any]:
    """Build the exact rational LP for the classical CHSH Bell inequality bound.

    Variables x_0..x_15 assign nonnegative probability weights to the 16 local
    deterministic assignments (a0, a1, b0, b1) in {-1, +1}^4 subject to
    sum_i x_i <= 1, maximizing sum_i (a0*b0 + a0*b1 + a1*b0 - a1*b1) * x_i.
    """
    coefficients = [a0 * b0 + a0 * b1 + a1 * b0 - a1 * b1 for a0, a1, b0, b1 in CHSH_ASSIGNMENTS]
    return {
        "A": [[1] * len(CHSH_ASSIGNMENTS)],
        "b": [1],
        "c": coefficients,
        "target_value": target_value,
    }


def _run_chsh_rational_lp(
    inputs: dict[str, Any],
    parameters: dict[str, Any],
    resource_limit: dict[str, Any],
    seed: int | None,
) -> dict[str, Any]:
    del parameters, seed
    max_iterations = resource_limit.get("max_iterations")
    if max_iterations is not None and max_iterations < len(CHSH_ASSIGNMENTS):
        raise ComputationError("Resource limit max_iterations is too small for the 16 CHSH vertices.")
    target = inputs.get("target_value", 2)
    spec = chsh_lp_spec(target_value=target)
    coefficients = spec["c"]
    best_index = max(range(len(coefficients)), key=lambda idx: coefficients[idx])
    best_value = coefficients[best_index]
    primal = [1 if idx == best_index else 0 for idx in range(len(coefficients))]
    dual = [best_value]
    witness = {"primal": primal, "dual": dual}
    return {
        "spec": spec,
        "witness": witness,
        "claimed_value": str(Fraction(best_value)),
        "optimal_assignment": dict(zip(("a0", "a1", "b0", "b1"), CHSH_ASSIGNMENTS[best_index], strict=True)),
        "precision": {"arithmetic": "exact_rational"},
        "coverage": {"domain_size": len(CHSH_ASSIGNMENTS), "checked_count": len(CHSH_ASSIGNMENTS), "complete": True},
    }


def _run_chsh_numeric_sweep(
    inputs: dict[str, Any],
    parameters: dict[str, Any],
    resource_limit: dict[str, Any],
    seed: int | None,
) -> dict[str, Any]:
    del inputs
    samples = int(parameters.get("samples", 64))
    tolerance = float(parameters.get("tolerance", 1e-6))
    if samples < 1:
        raise ComputationError("Numeric sweep requires at least one sample.")
    max_iterations = resource_limit.get("max_iterations")
    if max_iterations is not None and samples > max_iterations:
        raise ComputationError("Requested sample count exceeds resource_limit.max_iterations.")
    if seed is None:
        raise ComputationError("Numeric sweep requires an explicit integer seed for reproducibility.")
    rng = random.Random(seed)
    best = -4.0
    for _ in range(samples):
        weights = [rng.random() for _ in CHSH_ASSIGNMENTS]
        total = sum(weights)
        probs = [w / total for w in weights]
        value = sum(
            p * (a0 * b0 + a0 * b1 + a1 * b0 - a1 * b1)
            for p, (a0, a1, b0, b1) in zip(probs, CHSH_ASSIGNMENTS, strict=True)
        )
        if value > best:
            best = value
    return {
        "observed_value": round(best, 9),
        "samples": samples,
        "precision": {"arithmetic": "float64", "tolerance": tolerance},
        "coverage": {"domain_size": None, "checked_count": samples, "complete": False},
    }


def _run_chsh_bounded_search(
    inputs: dict[str, Any],
    parameters: dict[str, Any],
    resource_limit: dict[str, Any],
    seed: int | None,
) -> dict[str, Any]:
    del inputs
    limit = int(parameters.get("max_assignments", 8))
    if not 1 <= limit <= len(CHSH_ASSIGNMENTS):
        raise ComputationError("max_assignments must be between 1 and 16.")
    max_iterations = resource_limit.get("max_iterations")
    if max_iterations is not None and limit > max_iterations:
        raise ComputationError("max_assignments exceeds resource_limit.max_iterations.")
    ordered = list(CHSH_ASSIGNMENTS)
    if seed is not None:
        rng = random.Random(seed)
        rng.shuffle(ordered)
    subset = ordered[:limit]
    best_tuple = max(
        subset, key=lambda item: item[0] * item[2] + item[0] * item[3] + item[1] * item[2] - item[1] * item[3]
    )
    best_value = (
        best_tuple[0] * best_tuple[2]
        + best_tuple[0] * best_tuple[3]
        + best_tuple[1] * best_tuple[2]
        - best_tuple[1] * best_tuple[3]
    )
    return {
        "observed_value": best_value,
        "best_assignment": dict(zip(("a0", "a1", "b0", "b1"), best_tuple, strict=True)),
        "precision": {"arithmetic": "exact_integer"},
        "coverage": {
            "domain_size": len(CHSH_ASSIGNMENTS),
            "checked_count": len(subset),
            "complete": len(subset) == len(CHSH_ASSIGNMENTS),
        },
    }


def _run_exact_optimization_witness(domain_name: str):
    def _runner(
        inputs: dict[str, Any],
        parameters: dict[str, Any],
        resource_limit: dict[str, Any],
        seed: int | None,
    ) -> dict[str, Any]:
        del parameters, resource_limit, seed
        if "spec" not in inputs or "witness" not in inputs:
            raise ComputationError("Supply both 'spec' and 'witness' in inputs.")
        spec = deepcopy(inputs["spec"])
        witness = deepcopy(inputs["witness"])
        handler = production_domains.get(domain_name)
        claim = handler.public_claim(spec, "Computation scope check")
        checked = handler.verify_certificate(claim, witness)
        return {
            "spec": spec,
            "witness": witness,
            "claimed_value": checked["objective"],
            "precision": {"arithmetic": "exact_rational"},
            "coverage": {"domain_size": None, "checked_count": 1, "complete": True},
        }

    return _runner


_ADAPTERS: dict[str, ComputationAdapter] = {
    "chsh-rational-lp": ComputationAdapter(
        name="chsh-rational-lp",
        version="1",
        domain="linear-program",
        evidence_class="exact_certificate",
        run=_run_chsh_rational_lp,
    ),
    "chsh-numeric-sweep": ComputationAdapter(
        name="chsh-numeric-sweep",
        version="1",
        domain="linear-program",
        evidence_class="numeric_observation",
        run=_run_chsh_numeric_sweep,
    ),
    "chsh-bounded-search": ComputationAdapter(
        name="chsh-bounded-search",
        version="1",
        domain="linear-program",
        evidence_class="bounded_search",
        run=_run_chsh_bounded_search,
    ),
    "exact-lp-witness": ComputationAdapter(
        name="exact-lp-witness",
        version="1",
        domain="linear-program",
        evidence_class="exact_certificate",
        run=_run_exact_optimization_witness("linear-program"),
    ),
    "exact-sdp-witness": ComputationAdapter(
        name="exact-sdp-witness",
        version="1",
        domain="semidefinite-program",
        evidence_class="exact_certificate",
        run=_run_exact_optimization_witness("semidefinite-program"),
    ),
}


def register_adapter(adapter: ComputationAdapter) -> None:
    if adapter.evidence_class not in EVIDENCE_CLASSES:
        raise ComputationError(f"Unsupported evidence class: {adapter.evidence_class!r}")
    _ADAPTERS[adapter.name] = adapter


def get_adapter(name: str) -> ComputationAdapter:
    adapter = _ADAPTERS.get(name)
    if adapter is None:
        raise ComputationError(f"Unknown computation adapter: {name!r}")
    return adapter


def _validate_resource_limit(limit: dict[str, Any] | None) -> dict[str, Any]:
    resolved = {"max_seconds": 30, "max_iterations": 10000} if limit is None else dict(limit)
    if not isinstance(resolved, dict):
        raise ComputationError("resource_limit must be an object.")
    max_seconds = resolved.get("max_seconds")
    if max_seconds is not None and (
        isinstance(max_seconds, bool) or not isinstance(max_seconds, (int, float)) or max_seconds <= 0
    ):
        raise ComputationError("resource_limit.max_seconds must be positive.")
    max_iterations = resolved.get("max_iterations")
    if max_iterations is not None and (type(max_iterations) is not int or max_iterations <= 0):
        raise ComputationError("resource_limit.max_iterations must be a positive integer.")
    return resolved


def _validate_dependencies(dependencies: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if dependencies is None:
        return []
    if not isinstance(dependencies, list):
        raise ComputationError("dependencies must be a list.")
    normalized = []
    for item in dependencies:
        if not isinstance(item, dict):
            raise ComputationError("Each dependency must be an object.")
        kind = item.get("kind")
        sha = item.get("sha256")
        if kind not in ("source", "verifier", "environment", "basis"):
            raise ComputationError(f"Unsupported dependency kind: {kind!r}")
        if not isinstance(sha, str) or len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            raise ComputationError("Each dependency requires a 64-char lowercase sha256 digest.")
        entry = {"kind": kind, "sha256": sha}
        if item.get("id") is not None:
            entry["id"] = str(item["id"])
        if item.get("label") is not None:
            entry["label"] = str(item["label"])
        normalized.append(entry)
    return sorted(normalized, key=lambda row: (row["kind"], row["sha256"], row.get("id", "")))


def _scope_payload(
    adapter: ComputationAdapter,
    input_sha256: str,
    parameters: dict[str, Any],
    resource_limit: dict[str, Any],
    seed: int | None,
    dependencies: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "format_version": FORMAT_VERSION,
        "adapter": {
            "name": adapter.name,
            "version": adapter.version,
            "code_version": adapter.code_version,
            "domain": adapter.domain,
        },
        "evidence_class": adapter.evidence_class,
        "input_sha256": input_sha256,
        "parameters": parameters,
        "resource_limit": resource_limit,
        "seed": seed,
        "dependencies": dependencies,
    }


def _write_archive(output_dir: Path, archive: dict[str, Any]) -> Path:
    directory = Path(output_dir)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    archive_path = directory / "computation.json"
    archive_path.write_text(json.dumps(archive, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    return archive_path


def run_computation(
    adapter_name: str,
    inputs: dict[str, Any],
    *,
    output_dir: Path,
    parameters: dict[str, Any] | None = None,
    resource_limit: dict[str, Any] | None = None,
    seed: int | None = None,
    dependencies: list[dict[str, Any]] | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Run a bounded public computation under an exact scope and write a replayable archive."""
    if not isinstance(inputs, dict):
        raise ComputationError("Computation inputs must be a JSON object.")
    if seed is not None and type(seed) is not int:
        raise ComputationError("Computation seed must be an integer or None.")
    adapter = get_adapter(adapter_name)
    params = {} if parameters is None else deepcopy(parameters)
    if not isinstance(params, dict):
        raise ComputationError("Computation parameters must be a JSON object.")
    limits = _validate_resource_limit(resource_limit)
    deps = _validate_dependencies(dependencies)
    clean_inputs = deepcopy(inputs)
    input_sha256 = fingerprint(clean_inputs)

    started = monotonic()
    raw_result = adapter.run(deepcopy(clean_inputs), deepcopy(params), deepcopy(limits), seed)
    elapsed_ms = round((monotonic() - started) * 1000, 3)
    max_seconds = limits.get("max_seconds")
    if max_seconds is not None and elapsed_ms > max_seconds * 1000:
        raise ComputationError(f"Computation exceeded resource_limit.max_seconds ({max_seconds}s).")

    if not isinstance(raw_result, dict):
        raise ComputationError("Computation adapter must return a JSON object.")
    precision = raw_result.get("precision")
    coverage = raw_result.get("coverage")
    certificate_sha256 = None
    if adapter.evidence_class == "exact_certificate":
        if "spec" not in raw_result or "witness" not in raw_result:
            raise ComputationError("Exact certificate computations must return 'spec' and 'witness'.")
        certificate_sha256 = fingerprint(raw_result["witness"])

    scope = _scope_payload(adapter, input_sha256, params, limits, seed, deps)
    scope_sha256 = fingerprint(scope)
    result_sha256 = fingerprint(raw_result)

    body = {
        "format_version": FORMAT_VERSION,
        "computation_id": str(uuid4()),
        "sensitivity": "public",
        "adapter": scope["adapter"],
        "evidence_class": adapter.evidence_class,
        "inputs": clean_inputs,
        "input_sha256": input_sha256,
        "parameters": params,
        "resource_limit": limits,
        "precision": precision,
        "coverage": coverage,
        "seed": seed,
        "dependencies": deps,
        "scope_sha256": scope_sha256,
        "result": raw_result,
        "result_sha256": result_sha256,
        "certificate_sha256": certificate_sha256,
        "elapsed_ms": elapsed_ms,
    }
    digest_fields = {key: value for key, value in body.items() if key != "elapsed_ms"}
    archive = {**body, "archive_sha256": fingerprint(digest_fields)}
    path = _write_archive(Path(output_dir), archive)
    return path, archive


def load_archive(archive_path: Path) -> dict[str, Any]:
    path = Path(archive_path)
    if path.is_dir():
        path = path / "computation.json"
    try:
        archive = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ComputationError("Computation archive could not be read.") from error
    if not isinstance(archive, dict) or archive.get("format_version") != FORMAT_VERSION:
        raise ComputationError("Expected a version 1 computation archive.")
    if archive.get("sensitivity") != "public":
        raise ComputationError("Only public computation archives are supported.")
    digest_fields = {key: value for key, value in archive.items() if key not in ("elapsed_ms", "archive_sha256")}
    if fingerprint(digest_fields) != archive.get("archive_sha256"):
        raise ComputationError("Computation archive integrity digest mismatch.")
    if fingerprint(archive["inputs"]) != archive.get("input_sha256"):
        raise ComputationError("Computation input digest mismatch.")
    if fingerprint(archive["result"]) != archive.get("result_sha256"):
        raise ComputationError("Computation result digest mismatch.")
    if archive.get("evidence_class") == "exact_certificate":
        witness = archive["result"].get("witness")
        if witness is None or fingerprint(witness) != archive.get("certificate_sha256"):
            raise ComputationError("Computation certificate digest mismatch.")
    return archive


def check_computation_certificate(archive: dict[str, Any], frozen_claim: dict[str, Any]) -> dict[str, Any]:
    """Route an exact computation witness to the registered independent checker under the frozen scope."""
    if archive.get("evidence_class") != "exact_certificate":
        raise ComputationError("Only exact_certificate computations may enter the exact certificate checker.")
    result = archive["result"]
    witness = result.get("witness")
    if witness is None or fingerprint(witness) != archive.get("certificate_sha256"):
        raise ComputationError("Corrupted computation certificate: digest mismatch.")
    domain_name = frozen_claim.get("domain")
    if domain_name != archive["adapter"]["domain"]:
        raise ComputationError("Computation domain does not match the frozen claim domain.")
    if json_text(result.get("spec")) != json_text(frozen_claim.get("small_case_spec")):
        raise ComputationError("Computation witness scope differs from the frozen claim inputs.")
    handler = production_domains.get(domain_name)
    return handler.verify_certificate(frozen_claim, witness)


def replay_computation(archive_path: Path, *, verify_exact: bool = True) -> dict[str, Any]:
    """Re-execute a recorded public computation from its archived scope and verify exact reproduction."""
    archive = load_archive(archive_path)
    meta = archive["adapter"]
    adapter = get_adapter(meta["name"])
    if adapter.version != meta["version"] or adapter.code_version != meta["code_version"]:
        raise ComputationError("Computation adapter version or code revision differs from the archive.")
    if adapter.evidence_class != archive["evidence_class"]:
        raise ComputationError("Computation evidence class differs from the registered adapter.")
    expected_scope = _scope_payload(
        adapter,
        archive["input_sha256"],
        archive["parameters"],
        archive["resource_limit"],
        archive["seed"],
        archive["dependencies"],
    )
    if fingerprint(expected_scope) != archive["scope_sha256"]:
        raise ComputationError("Computation scope digest mismatch.")

    replayed = adapter.run(
        deepcopy(archive["inputs"]),
        deepcopy(archive["parameters"]),
        deepcopy(archive["resource_limit"]),
        archive["seed"],
    )
    if fingerprint(replayed) != archive["result_sha256"]:
        raise ComputationError("Computation replay produced a different result digest.")

    checker_result = None
    if verify_exact and archive["evidence_class"] == "exact_certificate":
        handler = production_domains.get(adapter.domain)
        synthetic_claim = handler.public_claim(replayed["spec"], "Replay verification check")
        checker_result = handler.verify_certificate(synthetic_claim, replayed["witness"])

    return {
        "reproducible": True,
        "computation_id": archive["computation_id"],
        "adapter": meta,
        "evidence_class": archive["evidence_class"],
        "scope_sha256": archive["scope_sha256"],
        "input_sha256": archive["input_sha256"],
        "result_sha256": archive["result_sha256"],
        "certificate_sha256": archive["certificate_sha256"],
        "checker_result": checker_result,
    }
