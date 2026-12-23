"""Deterministic fan-out/join merge and provenance checks for literature-research Squads (#402)."""

from collections import defaultdict

from research_multiplier.protocol.serialization import fingerprint


LITERATURE_TEMPLATE_ID = "literature-research"
DEFAULT_MAX_CONCURRENCY = 2
PARTIAL_POLICIES = ("require_all", "allow_partial")


class LiteratureBudgetExceeded(ValueError):
    """Raised when accumulated branch usage exceeds the run-wide token budget."""


def branch_tokens(branch):
    usage = branch.get("usage")
    if not isinstance(usage, dict):
        return 0
    total = 0
    for key in ("input_tokens", "output_tokens", "total_tokens"):
        value = usage.get(key)
        if type(value) is int and value > 0:
            if key == "total_tokens":
                return value
            total += value
    return total


def _source_status(source_pins, current_sources):
    if current_sources is None:
        return []
    current_by_ref = {entry["reference_id"]: entry for entry in current_sources}
    issues = []
    for pin in source_pins:
        ref = pin["reference_id"]
        pinned_sha = pin["sha256"]
        live = current_by_ref.get(ref)
        if live is None or live.get("status") == "unavailable":
            issues.append(
                {
                    "reference_id": ref,
                    "pinned_sha256": pinned_sha,
                    "current_sha256": None,
                    "status": "unavailable",
                }
            )
        elif live.get("sha256") != pinned_sha:
            issues.append(
                {
                    "reference_id": ref,
                    "pinned_sha256": pinned_sha,
                    "current_sha256": live.get("sha256"),
                    "status": "changed",
                }
            )
    return issues


def merge_literature_branches(
    branches,
    *,
    source_pins,
    current_sources=None,
    partial_policy="require_all",
    token_budget=None,
):
    """Merge branch outputs into one deduplicated literature report and reviewer packet.

    Preserves distinct versions when two citations share a ``reference_id`` but differ
    by ``sha256``, highlights conflicting findings across branches on the same topic,
    records incomplete coverage (missing branches and uncited approved sources), and
    attributes changed or unavailable sources to the same Work.
    """
    if partial_policy not in PARTIAL_POLICIES:
        raise ValueError(f"Unsupported partial_policy: {partial_policy!r}")

    total_tokens = sum(branch_tokens(branch) for branch in branches)
    budget_exceeded = token_budget is not None and total_tokens > token_budget

    completed = [branch for branch in branches if branch.get("state") == "completed"]
    incomplete_branches = [
        {"branch_key": branch["branch_key"], "state": branch.get("state"), "error": branch.get("error")}
        for branch in branches
        if branch.get("state") != "completed"
    ]

    citations = {}
    cited_refs = set()
    findings_by_topic = defaultdict(list)

    for branch in sorted(completed, key=lambda item: item["branch_key"]):
        branch_key = branch["branch_key"]
        payload = branch.get("payload") or {}
        receipt_sha = branch.get("result_sha256")

        for cite in payload.get("citations", ()):
            ref = cite["reference_id"]
            sha = cite["sha256"]
            cited_refs.add(ref)
            key = (ref, sha)
            record = citations.setdefault(
                key,
                {
                    "reference_id": ref,
                    "sha256": sha,
                    "passages": [],
                    "branch_keys": [],
                    "receipt_sha256s": [],
                },
            )
            passage = cite.get("passage")
            if passage and passage not in record["passages"]:
                record["passages"].append(passage)
            if branch_key not in record["branch_keys"]:
                record["branch_keys"].append(branch_key)
            if receipt_sha and receipt_sha not in record["receipt_sha256s"]:
                record["receipt_sha256s"].append(receipt_sha)

        for finding in payload.get("findings", ()):
            topic = str(finding.get("topic", "")).strip().lower()
            if not topic:
                continue
            findings_by_topic[topic].append(
                {
                    "branch_key": branch_key,
                    "agent_id": branch.get("agent_id"),
                    "receipt_sha256": receipt_sha,
                    "stance": str(finding.get("stance", "")).strip().lower(),
                    "claim": str(finding.get("claim", "")).strip(),
                    "citations": [
                        {"reference_id": c["reference_id"], "sha256": c["sha256"]} for c in finding.get("citations", ())
                    ],
                }
            )

    deduplicated_sources = [citations[key] for key in sorted(citations)]
    disagreements = []
    for topic in sorted(findings_by_topic):
        entries = findings_by_topic[topic]
        stances = {entry["stance"] for entry in entries if entry["stance"]}
        if len(stances) > 1:
            disagreements.append(
                {
                    "topic": topic,
                    "stances": sorted(stances),
                    "entries": entries,
                }
            )

    approved_refs = sorted({pin["reference_id"] for pin in source_pins})
    uncovered_sources = [ref for ref in approved_refs if ref not in cited_refs]
    source_issues = _source_status(source_pins, current_sources)

    partial_result = bool(incomplete_branches)
    if budget_exceeded:
        join_decision = "blocked_budget_exceeded"
    elif partial_result and partial_policy == "require_all":
        join_decision = "blocked_incomplete_branches"
    elif not completed:
        join_decision = "blocked_no_completed_branches"
    elif partial_result:
        join_decision = "partial_result"
    else:
        join_decision = "complete"

    merged = {
        "template_id": LITERATURE_TEMPLATE_ID,
        "partial_policy": partial_policy,
        "join_decision": join_decision,
        "partial_result": partial_result,
        "total_tokens": total_tokens,
        "budget_exceeded": budget_exceeded,
        "completed_branch_keys": [
            branch["branch_key"] for branch in sorted(completed, key=lambda item: item["branch_key"])
        ],
        "incomplete_branches": incomplete_branches,
        "sources": deduplicated_sources,
        "uncovered_sources": uncovered_sources,
        "disagreements": disagreements,
        "source_issues": source_issues,
        "reviewer_packet": {
            "cited_versions": [
                {
                    "reference_id": entry["reference_id"],
                    "sha256": entry["sha256"],
                    "passages": entry["passages"],
                    "branch_keys": entry["branch_keys"],
                }
                for entry in deduplicated_sources
            ],
            "disagreements": disagreements,
            "uncovered_sources": uncovered_sources,
            "source_issues": source_issues,
        },
    }
    return {**merged, "merged_sha256": fingerprint(merged)}


def build_literature_delivery(merged):
    """Wrap a merged literature report in the shared Agent Work delivery shape."""
    summary = (
        f"Merged {len(merged['completed_branch_keys'])} branch(es): "
        f"{len(merged['sources'])} source version(s), "
        f"{len(merged['disagreements'])} disagreement(s), "
        f"{len(merged['uncovered_sources'])} uncovered source(s)"
    )
    if merged["incomplete_branches"]:
        summary += f", {len(merged['incomplete_branches'])} incomplete branch(es)"
    lines = [
        f"Join decision: {merged['join_decision']}",
        f"Policy: {merged['partial_policy']}",
        f"Total tokens: {merged['total_tokens']}",
        f"Merged digest: {merged['merged_sha256']}",
        "",
        "Sources:",
    ]
    for source in merged["sources"]:
        lines.append(
            f"- {source['reference_id']}@{source['sha256'][:12]} (branches: {', '.join(source['branch_keys'])})"
        )
    if merged["disagreements"]:
        lines.append("")
        lines.append("Disagreements:")
        for item in merged["disagreements"]:
            lines.append(f"- {item['topic']}: {', '.join(item['stances'])}")
    if merged["uncovered_sources"]:
        lines.append("")
        lines.append(f"Uncovered sources: {', '.join(merged['uncovered_sources'])}")
    if merged["source_issues"]:
        lines.append("")
        lines.append("Source issues:")
        for issue in merged["source_issues"]:
            lines.append(f"- {issue['reference_id']}: {issue['status']}")
    checks = ["deduplicated_sources", "reviewer_packet_attached"]
    if not merged["incomplete_branches"]:
        checks.append("all_branches_completed")
    if not merged["source_issues"]:
        checks.append("source_versions_current")
    return {
        "kind": "draft",
        "summary": summary,
        "body": "\n".join(lines),
        "checks": checks,
        "literature_report": merged,
        "reviewer_packet": merged["reviewer_packet"],
    }
