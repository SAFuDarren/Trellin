# SPDX-License-Identifier: Apache-2.0
"""Offline unit tests for reproducible computation archives and CHSH rational LP certificates (#78)."""

import json

import pytest

from research_multiplier.domain_packages import production_domains, reproducible_computation as comp


pytestmark = pytest.mark.offline


def test_chsh_exact_lp_archive_replay_and_checker_verification(tmp_path):
    dep_sha = "a" * 64
    archive_path, archive = comp.run_computation(
        "chsh-rational-lp",
        {"target_value": 2},
        output_dir=tmp_path / "chsh-run",
        parameters={"formulation": "deterministic-16-vertex"},
        resource_limit={"max_seconds": 10, "max_iterations": 64},
        seed=None,
        dependencies=[{"kind": "source", "id": "chsh-1969", "sha256": dep_sha}],
    )
    assert archive["evidence_class"] == "exact_certificate"
    assert archive["adapter"]["name"] == "chsh-rational-lp"
    assert archive["adapter"]["version"] == "1"
    assert len(archive["adapter"]["code_version"]) == 64
    assert archive["precision"] == {"arithmetic": "exact_rational"}
    assert archive["result"]["claimed_value"] == "2"
    assert archive["dependencies"] == [{"kind": "source", "id": "chsh-1969", "sha256": dep_sha}]

    # Independent replay reproduces the exact digest and checker verdict.
    replayed = comp.replay_computation(archive_path)
    assert replayed["reproducible"] is True
    assert replayed["result_sha256"] == archive["result_sha256"]
    assert replayed["checker_result"]["objective"] == "2"
    assert replayed["checker_result"]["target"] == "2"
    assert "evidence_kind" not in replayed["checker_result"]

    # Matching frozen claim accepts exact certificate.
    lp = production_domains.get("linear-program")
    matching_claim = lp.public_claim(comp.chsh_lp_spec(target_value=2), "CHSH classical bound is 2")
    verified = comp.check_computation_certificate(archive, matching_claim)
    assert verified["objective"] == "2"
    assert verified["target"] == "2"
    assert verified["primal_feasible"] is True
    assert verified["dual_feasible"] is True
    assert verified["objectives_match"] is True


def test_chsh_wrong_target_refuted_and_corrupted_or_relaxed_rejected(tmp_path):
    lp = production_domains.get("linear-program")

    # Wrong target (3 instead of 2) is refuted under the original CHSH LP assumptions.
    archive_path, archive = comp.run_computation(
        "chsh-rational-lp",
        {"target_value": 3},
        output_dir=tmp_path / "chsh-refute",
    )
    wrong_claim = lp.public_claim(comp.chsh_lp_spec(target_value=3), "CHSH classical bound is 3")
    refuted = comp.check_computation_certificate(archive, wrong_claim)
    assert refuted["objective"] == "2"
    assert refuted["target"] == "3"
    assert refuted["evidence_kind"] == "counterexample"

    # Relaxed / modified scope is rejected (witness scope does not match frozen claim inputs).
    relaxed_spec = comp.chsh_lp_spec(target_value=3)
    relaxed_spec["b"] = [2]
    relaxed_claim = lp.public_claim(relaxed_spec, "Relaxed CHSH bound")
    with pytest.raises(comp.ComputationError, match="scope differs"):
        comp.check_computation_certificate(archive, relaxed_claim)

    # Tampered witness inside archive is rejected by integrity check and checker.
    corrupted = json.loads(archive_path.read_text(encoding="utf-8"))
    corrupted["result"]["witness"]["dual"] = [1]
    bad_path = tmp_path / "corrupted.json"
    bad_path.write_text(json.dumps(corrupted), encoding="utf-8")
    with pytest.raises(comp.ComputationError, match="integrity digest mismatch"):
        comp.replay_computation(bad_path)

    # Corrupted witness even if passed directly to the exact LP checker is rejected.
    with pytest.raises(ValueError, match="feasible"):
        lp.verify_certificate(wrong_claim, {"primal": archive["result"]["witness"]["primal"], "dual": [1]})


def test_numeric_observations_and_bounded_searches_stay_distinct_from_exact(tmp_path):
    num_path, num_archive = comp.run_computation(
        "chsh-numeric-sweep",
        {"label": "chsh-random-convex-combinations"},
        output_dir=tmp_path / "numeric",
        parameters={"samples": 32, "tolerance": 1e-6},
        resource_limit={"max_seconds": 10, "max_iterations": 100},
        seed=42,
    )
    assert num_archive["evidence_class"] == "numeric_observation"
    assert num_archive["precision"] == {"arithmetic": "float64", "tolerance": 1e-6}
    assert num_archive["seed"] == 42
    assert num_archive["certificate_sha256"] is None
    assert comp.replay_computation(num_path)["reproducible"] is True

    bounded_path, bounded_archive = comp.run_computation(
        "chsh-bounded-search",
        {"label": "chsh-partial-vertices"},
        output_dir=tmp_path / "bounded",
        parameters={"max_assignments": 6},
        resource_limit={"max_seconds": 10, "max_iterations": 16},
        seed=7,
    )
    assert bounded_archive["evidence_class"] == "bounded_search"
    assert bounded_archive["coverage"] == {"domain_size": 16, "checked_count": 6, "complete": False}
    assert bounded_archive["certificate_sha256"] is None
    assert comp.replay_computation(bounded_path)["reproducible"] is True

    lp = production_domains.get("linear-program")
    claim = lp.public_claim(comp.chsh_lp_spec(target_value=2), "CHSH classical bound is 2")
    for non_exact in (num_archive, bounded_archive):
        with pytest.raises(comp.ComputationError, match="Only exact_certificate"):
            comp.check_computation_certificate(non_exact, claim)


def test_resource_limit_and_seed_validation(tmp_path):
    with pytest.raises(comp.ComputationError, match="max_iterations"):
        comp.run_computation(
            "chsh-rational-lp",
            {"target_value": 2},
            output_dir=tmp_path / "too-small",
            resource_limit={"max_seconds": 5, "max_iterations": 4},
        )
    with pytest.raises(comp.ComputationError, match="explicit integer seed"):
        comp.run_computation(
            "chsh-numeric-sweep",
            {"label": "no-seed"},
            output_dir=tmp_path / "no-seed",
            parameters={"samples": 10},
        )
