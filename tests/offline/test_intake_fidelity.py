"""Recorded loopback replies for the private intake fidelity review."""

from copy import deepcopy
import json
from types import SimpleNamespace
from uuid import UUID

import pytest

from research_multiplier import model_adapters
from research_multiplier.models.model_errors import ModelFailure
from research_multiplier.policy import project_budget
from research_multiplier.storage import paths
from research_multiplier.storage.artifacts import Artifacts
from research_multiplier.storage.postgres import DatabaseOperationError
from research_multiplier.workflows import intake_fidelity, workbench_intake


pytestmark = pytest.mark.offline

_ID = "2537f577-8dc5-4714-a977-8f489373ad5c"
_MODEL = "synthetic-review:latest"
_QUOTE = "Every small natural number other than zero satisfies the sum law."
_EXPLANATION = "Synthetic author explanation to retain within Review."
_OTHER_NOTES = "An unrelated synthetic research note."
_LEAN = "∀ n : Nat, Workbook.small n → n + 0 = n"
_DEFINITION = {"declaration": "Workbook.small", "proposition": "∀ n : Nat, Workbook.small n ↔ n < 10"}
_READ_BACK = {
    "premises": ["n is small."], "quantifiers": ["For all natural numbers n."],
    "definitions": ["Small means less than ten."], "conclusion": "Adding zero yields n.",
}
_COMPARISON = {
    "status": "difference_found", "reason": "The Lean proposition covers zero.",
    "findings": [{"category": "assumptions", "description": "The source excludes zero, but the proposition does not."}],
}
_DOCUMENT = {"id": _ID, "sha256": "a" * 64, "item_id": "i1", "model": _MODEL, "definition_ids": ["i2"]}


@pytest.fixture
def recorded(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "object_store", lambda: tmp_path)
    monkeypatch.setattr(paths, "validate_project_write", lambda location: location)
    raw = {
        "title": "Synthetic title", "domain": "lean-core", "objective": "Synthetic objective",
        "sensitivity": "restricted", "notes": f"{_OTHER_NOTES}\n{_QUOTE}\n",
    }
    ref = Artifacts(tmp_path, workspace=False).put(raw)
    row = {
        "id": UUID(_ID), "intake_sha256": _DOCUMENT["sha256"], "goal_id": None,
        "comparison": [{"id": identifier, "status": "confirm_scope"} for identifier in ("i1", "i2", "i3")],
        "body": {
            **{key: raw[key] for key in ("title", "objective", "domain", "sensitivity")}, "notes": ref,
            "model": {"call": {"parameters": {"private_model": {"transport": "ollama-loopback"}}}},
            "items": [
                {"id": "i1", "origin": "model", "kind": "theorem", "natural": _QUOTE,
                 "question": _EXPLANATION, "formal": {"lean": {"proposition": _LEAN}}},
                {"id": "i2", "origin": "model", "kind": "definition", "natural": "Small means less than ten.",
                 "formal": {"lean": _DEFINITION.copy()}},
                {"id": "i3", "origin": "model", "kind": "definition", "natural": "Large means ten or more.",
                 "formal": {"lean": {"declaration": "Workbook.large", "proposition": "10 ≤ 11"}}},
            ],
        },
    }
    case = SimpleNamespace(
        row=row, queries=[], user={"id": UUID(_ID)}, quotes_file=tmp_path / ref["sha256"],
        probes=[], chat=[], accounting=[], response=[deepcopy(_READ_BACK), deepcopy(_COMPARISON)],
        catalog=[{"name": _MODEL, "size": 1}], budget_failure=None,
        identity_fault=None, intake_fault=None, on_probe=None,
    )

    def local_user():
        if case.identity_fault is not None:
            raise case.identity_fault
        return case.user

    def query(role, sql, identifier):
        assert role == "human" and sql == "SELECT * FROM rm.research_intake_status WHERE id = %s"
        assert identifier == UUID(_ID)
        case.queries.append(identifier)
        if case.intake_fault is not None:
            raise case.intake_fault
        return [case.row] if case.row else []

    store = SimpleNamespace(local_user=local_user, query=query)
    case.read = lambda callback, *args: callback(store, *args)
    monkeypatch.setattr(workbench_intake, "_catalog", lambda: case.catalog)

    def show(url, body, headers, timeout, *, use_proxy):
        assert url == "http://127.0.0.1:11434/api/show" and use_proxy is False
        assert body == {"model": f"{_MODEL}:local"} and not headers and timeout == 2
        case.probes.append(body)
        result = {"capabilities": ["completion"], "details": {"family": "synthetic"}}
        return case.on_probe(len(case.probes), result) if case.on_probe else result

    def chat(url, body, headers, timeout, *, use_proxy):
        assert url == "http://127.0.0.1:11434/api/chat" and use_proxy is False
        assert body["model"] == f"{_MODEL}:local" and body["stream"] is False
        assert body["options"]["num_predict"] == 1200 and timeout == 60
        assert set(headers) == {"Content-Type", "Accept"}
        case.chat.append(body)
        response = case.response.pop(0)
        if isinstance(response, ModelFailure):
            raise response
        if callable(response):
            response = response()
        return {"model": body["model"], "done": True, "done_reason": "stop",
                "message": {"content": json.dumps(response)}, "prompt_eval_count": 10, "eval_count": 10}

    def reserve(config, service, request):
        assert config.private and config.adapter_factory is None
        assert request["budget"]["max_model_calls"] == 1 and request["budget"]["max_attempts"] == 1
        case.accounting.append(service)
        if service == case.budget_failure:
            raise ModelFailure("project_budget_exhausted", "Synthetic project budget fixture.")

    monkeypatch.setattr(workbench_intake, "post_json", show)
    monkeypatch.setattr(model_adapters, "post_json", chat)
    monkeypatch.setattr(project_budget, "reserve", reserve)
    return case


def test_review_detail_advertises_only_supported_definition_choices_without_model_io(recorded):
    saved = deepcopy(recorded.row)
    detail = recorded.read(workbench_intake.review_detail, UUID(_ID))
    assert detail["source_fidelity"] == {"max_definitions": 4, "items": {
        "i1": [{"id": "i2", "declaration": "Workbook.small"}],
    }}
    assert "notes" not in detail
    assert _OTHER_NOTES not in json.dumps(detail)
    assert recorded.row == saved and recorded.queries == [UUID(_ID)]
    assert not recorded.probes and not recorded.chat and not recorded.accounting


@pytest.mark.parametrize("unavailable", ["closed", "old", "quote", "missing_source", "identity", "formalization"])
def test_review_detail_still_supports_manual_review_when_fidelity_is_unavailable(recorded, unavailable):
    body = recorded.row["body"]
    if unavailable == "closed":
        recorded.row["goal_id"] = UUID(_ID)
    elif unavailable == "old":
        body.pop("model")
    elif unavailable == "quote":
        body["items"][0]["natural"] = "A paraphrase that does not occur in the saved source."
    elif unavailable == "missing_source":
        recorded.quotes_file.unlink()
    elif unavailable == "identity":
        recorded.user = None
    else:
        body["items"][0]["formal"] = None
    detail = recorded.read(workbench_intake.review_detail, UUID(_ID))
    assert "source_fidelity" not in detail
    assert detail["status"] == ("confirmed" if unavailable == "closed" else "pending")
    assert detail["items"][0]["requires_decision"]
    assert not recorded.probes and not recorded.chat and not recorded.accounting


def test_review_detail_offers_transitive_definitions_while_the_request_requires_the_chain(recorded):
    items = recorded.row["body"]["items"]
    small = items[1]["formal"]["lean"]
    small["proposition"] = "∀ n : Nat, Workbook.small n ↔ Workbook.large n"
    detail = recorded.read(workbench_intake.review_detail, UUID(_ID))
    assert detail["source_fidelity"]["items"]["i1"] == [
        {"id": "i2", "declaration": "Workbook.small"},
        {"id": "i3", "declaration": "Workbook.large"},
    ]
    with pytest.raises(intake_fidelity.FidelityError, match=r"^intakeFidelity\.invalid$"):
        intake_fidelity.review(recorded.read, _DOCUMENT | {"definition_ids": ["i3"]})
    assert not recorded.chat
    result = intake_fidelity.review(recorded.read, _DOCUMENT | {"definition_ids": ["i2", "i3"]})
    assert result["definition_ids"] == ["i2", "i3"]
    assert json.loads(recorded.chat[0]["messages"][1]["content"]) == {
        "lean": _LEAN, "definitions": [small, items[2]["formal"]["lean"]],
    }


def test_separate_recorded_reads_flag_dropped_premise_without_recording_decision(recorded):
    saved = deepcopy(recorded.row)
    response = intake_fidelity.review(recorded.read, _DOCUMENT)
    assert response == _DOCUMENT | {"kind": "suggestion", "source_quote": _QUOTE, "read_back": _READ_BACK,
                                    "comparison": _COMPARISON}
    assert recorded.row == saved and len(recorded.queries) == 4
    assert len(recorded.probes) == 2
    assert recorded.accounting == ["intake-fidelity-blind", "intake-fidelity-comparison"]
    first, second = [request["messages"] for request in recorded.chat]
    assert [message["role"] for message in first] == [message["role"] for message in second] == ["system", "user"]
    assert first[0] != second[0]
    assert json.loads(first[1]["content"]) == {"lean": _LEAN, "definitions": [_DEFINITION]}
    assert json.loads(second[1]["content"]) == {
        "lean": _LEAN, "definitions": [_DEFINITION], "read_back": _READ_BACK, "source_quote": _QUOTE,
    }
    for excluded in (_EXPLANATION, _OTHER_NOTES, "Workbook.large", _ID, "Synthetic objective"):
        assert excluded not in json.dumps(recorded.chat)
    assert _QUOTE not in json.dumps(first)


@pytest.mark.parametrize("change", [
    {"source_quote": _QUOTE}, {"base_url": "https://external.invalid"}, {"id": "wrong"},
    {"sha256": "A" * 64}, {"item_id": []}, {"model": "external:cloud"}, {"model": f"{_MODEL}:local"},
    {"definition_ids": ["i2", "i2"]}, {"definition_ids": ["i1"]}, {"definition_ids": [{}]},
    {"definition_ids": ["i2", "i3"]}, {"definition_ids": ["i4"]},
])
def test_invalid_or_unrelated_model_inputs_are_rejected_before_dispatch(recorded, change):
    with pytest.raises(intake_fidelity.FidelityError) as error:
        intake_fidelity.review(recorded.read, _DOCUMENT | change)
    assert str(error.value) == "intakeFidelity.invalid"
    assert not recorded.probes and not recorded.chat and not recorded.accounting


@pytest.mark.parametrize(("change", "code"), [
    ("identity", "identity"), ("missing_packet", "missing"), ("missing_item", "missing"),
    ("digest", "stale"), ("confirmed", "stale"), ("public", "unsupported"), ("target", "unsupported"),
    ("foreign_provenance", "unsupported"), ("unsupported_lean", "unsupported"), ("comments", "unsupported"),
    ("missing_archive", "source_unavailable"), ("corrupt_archive", "source_unavailable"),
    ("unverified_quote", "source_unavailable"), ("no_local_model", "model_unavailable"),
])
def test_source_and_scope_fail_closed_without_completion(recorded, change, code):
    body = recorded.row["body"]
    item = body["items"][0]
    document = _DOCUMENT
    if change == "identity":
        recorded.user = None
    elif change == "missing_packet":
        recorded.row = None
    elif change == "missing_item":
        document = _DOCUMENT | {"item_id": "i4"}
    elif change == "digest":
        recorded.row["intake_sha256"] = "b" * 64
    elif change == "confirmed":
        recorded.row["goal_id"] = UUID(_ID)
    elif change == "public":
        body["sensitivity"] = "public"
    elif change == "target":
        body["target"] = {}
    elif change == "foreign_provenance":
        body["model"]["call"]["parameters"]["private_model"]["transport"] = "codex"
    elif change == "unsupported_lean":
        item["formal"]["lean"]["parameters"] = [{"name": "n", "type": "Nat"}]
    elif change == "comments":
        item["formal"]["lean"]["proposition"] += f" -- {_EXPLANATION}"
    elif change == "missing_archive":
        recorded.quotes_file.unlink()
    elif change == "corrupt_archive":
        recorded.quotes_file.write_text("{}")
    elif change == "unverified_quote":
        item["natural"] = "Invented quote."
    else:
        recorded.catalog.clear()

    with pytest.raises(intake_fidelity.FidelityError) as error:
        intake_fidelity.review(recorded.read, document)
    assert str(error.value) == f"intakeFidelity.{code}"
    assert not recorded.chat and not recorded.accounting


@pytest.mark.parametrize(("index", "value", "code"), [
    (0, {"premises": []}, "model_output"),
    (0, _READ_BACK | {"decision": "approve"}, "model_output"),
    (0, _READ_BACK | {"quantifiers": [""]}, "model_output"),
    (0, ModelFailure("timeout", "Provider content must not surface."), "model_failed"),
    (1, _COMPARISON | {"status": "no_difference_found"}, "model_output"),
    (1, _COMPARISON | {"findings": []}, "model_output"),
    (1, _COMPARISON | {"findings": [{"category": [], "description": "Synthetic"}]}, "model_output"),
    (1, ModelFailure("timeout", "Provider content must not surface."), "model_failed"),
])
def test_invalid_replies_are_sanitized_and_never_return_partial_suggestions(recorded, index, value, code):
    recorded.response[index] = value
    with pytest.raises(intake_fidelity.FidelityError) as error:
        intake_fidelity.review(recorded.read, _DOCUMENT)
    assert str(error.value) == f"intakeFidelity.{code}"
    assert len(recorded.chat) == index + 1
    assert recorded.row["goal_id"] is None


@pytest.mark.parametrize("index", [0, 1])
def test_confirmation_during_either_call_invalidates_the_suggestion(recorded, index):
    def confirmed():
        recorded.row["goal_id"] = UUID(_ID)
        return (_READ_BACK, _COMPARISON)[index]

    recorded.response[index] = confirmed
    with pytest.raises(intake_fidelity.FidelityError, match=r"^intakeFidelity\.stale$"):
        intake_fidelity.review(recorded.read, _DOCUMENT)
    assert len(recorded.chat) == index + 1


def test_quote_becoming_unavailable_after_blind_is_never_sent(recorded):
    def archive_removed():
        recorded.quotes_file.unlink()
        return _READ_BACK

    recorded.response[0] = archive_removed
    with pytest.raises(intake_fidelity.FidelityError, match=r"^intakeFidelity\.source_unavailable$"):
        intake_fidelity.review(recorded.read, _DOCUMENT)
    assert len(recorded.chat) == 1


@pytest.mark.parametrize(("stage", "calls"), [("blind", 0), ("comparison", 1)])
def test_budget_rejection_prevents_that_transport_call(recorded, stage, calls):
    recorded.budget_failure = f"intake-fidelity-{stage}"
    with pytest.raises(intake_fidelity.FidelityError, match=r"^intakeFidelity\.budget_exhausted$"):
        intake_fidelity.review(recorded.read, _DOCUMENT)
    assert len(recorded.chat) == calls
    assert recorded.accounting[-1] == recorded.budget_failure


def test_source_identical_to_formal_input_cannot_be_checked_blind(recorded):
    original = json.loads(recorded.quotes_file.read_bytes())
    original["notes"] = _LEAN
    recorded.row["body"]["notes"] = Artifacts(recorded.quotes_file.parent, workspace=False).put(original)
    recorded.row["body"]["items"][0]["natural"] = _LEAN
    with pytest.raises(intake_fidelity.FidelityError, match=r"^intakeFidelity\.unsupported$"):
        intake_fidelity.review(recorded.read, _DOCUMENT)
    assert not recorded.probes and not recorded.chat


def test_self_contained_item_can_find_no_difference_without_definitions(recorded):
    proposition = "∀ n : Nat, n ≠ 0 → n + 0 = n"
    recorded.row["body"]["items"][0]["formal"]["lean"]["proposition"] = proposition
    recorded.response[1] = {"status": "no_difference_found", "reason": "The assumption is present.", "findings": []}
    suggestion = intake_fidelity.review(recorded.read, _DOCUMENT | {"definition_ids": []})
    assert suggestion["comparison"]["status"] == "no_difference_found"
    assert json.loads(recorded.chat[0]["messages"][1]["content"]) == {"lean": proposition, "definitions": []}


@pytest.mark.parametrize("fault", ["identity_fault", "intake_fault"])
def test_database_fault_is_preserved_for_the_route_to_sanitize(recorded, fault):
    database_error = DatabaseOperationError("human", "08006", "Synthetic connection detail.", retryable=True)
    setattr(recorded, fault, database_error)
    with pytest.raises(DatabaseOperationError) as error:
        intake_fidelity.review(recorded.read, _DOCUMENT)
    assert error.value is database_error
    assert not recorded.probes and not recorded.chat and not recorded.accounting


@pytest.mark.parametrize(("probe", "calls"), [(1, 0), (2, 1)])
def test_confirmation_during_local_model_resolution_prevents_the_next_read(recorded, probe, calls):
    def confirmed(count, response):
        if count == probe:
            recorded.row["goal_id"] = UUID(_ID)
        return response

    recorded.on_probe = confirmed
    with pytest.raises(intake_fidelity.FidelityError, match=r"^intakeFidelity[.]stale$"):
        intake_fidelity.review(recorded.read, _DOCUMENT)
    assert len(recorded.chat) == len(recorded.accounting) == calls


@pytest.mark.parametrize("change", [{"remote_host": "https://external.invalid"}, {"details": {"family": "changed"}}])
def test_runtime_must_still_be_local_and_match_before_source_is_sent(recorded, change):
    recorded.on_probe = lambda count, response: response | change if count == 2 else response
    with pytest.raises(intake_fidelity.FidelityError, match=r"^intakeFidelity[.]model_unavailable$"):
        intake_fidelity.review(recorded.read, _DOCUMENT)
    assert len(recorded.probes) == 2 and len(recorded.chat) == len(recorded.accounting) == 1
    assert _QUOTE not in json.dumps(recorded.chat)


@pytest.mark.parametrize("formal_index", [0, 1])
def test_blind_does_not_send_author_explanation_copied_into_formal_input(recorded, formal_index):
    theorem, definition, _ = recorded.row["body"]["items"]
    author = "The selected reading uses elementary addition"
    owner = theorem if formal_index == 1 else definition
    owner["question"] = author
    formal = recorded.row["body"]["items"][formal_index]["formal"]["lean"]
    formal["proposition"] += " → " + author.replace(" uses ", "\n uses ")
    with pytest.raises(intake_fidelity.FidelityError, match=r"^intakeFidelity[.]unsupported$"):
        intake_fidelity.review(recorded.read, _DOCUMENT)
    assert not recorded.probes and not recorded.chat


def test_unambiguous_plain_prose_sentence_is_ineligible_as_lean(recorded):
    recorded.row["body"]["items"][0]["formal"]["lean"]["proposition"] = "Every natural number has a predecessor."
    with pytest.raises(intake_fidelity.FidelityError, match=r"^intakeFidelity[.]unsupported$"):
        intake_fidelity.review(recorded.read, _DOCUMENT)
    assert not recorded.probes and not recorded.chat


def test_public_intake_cloud_fidelity_enforces_d4_grant_and_blocks_restricted_drafts(recorded, monkeypatch):
    from contextlib import contextmanager

    conn_id = "9a33cb02-fa5c-40f4-bc2e-591c368e754e"
    cloud_doc = {"id": _ID, "sha256": _DOCUMENT["sha256"], "item_id": "i1",
                 "connection_id": conn_id, "definition_ids": ["i2"]}
    cloud_identity = {"id": conn_id, "provider": "openai", "model": "gpt-5-mini", "fingerprint": "f" * 64}
    cloud_config = SimpleNamespace(
        provider="openai", model="gpt-5-mini", family="openai", private=False, adapter_factory=None,
    )
    grant_state = {"granted": True}
    calls = []

    @contextmanager
    def _use(identifier):
        assert identifier == conn_id
        yield cloud_config, cloud_identity

    public_intake = SimpleNamespace(
        registry=SimpleNamespace(use=_use),
        _grant=lambda _store, identifier: ({"sha256": "g" * 64}, {"kind": "workbench_intake_grant"})
        if grant_state["granted"] and identifier == conn_id else None,
    )

    replies = [deepcopy(_READ_BACK), deepcopy(_COMPARISON)]

    def _complete(config, role, prompt, payload, _max_tokens, _timeout):
        calls.append((role, payload))
        return SimpleNamespace(output=replies.pop(0))

    monkeypatch.setattr(intake_fidelity, "complete_structured", _complete)

    # 1. Restricted drafts must NEVER be sent to a cloud connection even with an active grant.
    with pytest.raises(intake_fidelity.FidelityError, match=r"^intakeFidelity[.]unsupported$"):
        intake_fidelity.review(recorded.read, cloud_doc, public_intake=public_intake)
    assert not calls

    # Convert draft to a genuine D4 public cloud-imported draft.
    recorded.row["body"]["sensitivity"] = "public"
    recorded.row["body"]["model"] = {
        "call": {"parameters": {"workbench_public_intake": {"sha256": "1" * 64}}},
    }

    # 2. Without a standing project grant (D4, #355), cloud fidelity check fails closed.
    grant_state["granted"] = False
    with pytest.raises(intake_fidelity.FidelityError, match=r"^intakeFidelity[.]authorization_required$"):
        intake_fidelity.review(recorded.read, cloud_doc, public_intake=public_intake)
    assert not calls

    # 3. With a standing grant, both independent readings execute and flag the dropped premise.
    grant_state["granted"] = True
    detail = recorded.read(workbench_intake.review_detail, UUID(_ID))
    assert detail["source_fidelity"] == {"max_definitions": 4, "items": {
        "i1": [{"id": "i2", "declaration": "Workbook.small"}],
    }}
    response = intake_fidelity.review(recorded.read, cloud_doc, public_intake=public_intake)
    assert response["kind"] == "suggestion"
    assert response["connection_id"] == conn_id
    assert response["model"] == "gpt-5-mini"
    assert response["comparison"]["status"] == "difference_found"
    assert [role for role, _ in calls] == ["intake-fidelity-blind", "intake-fidelity-comparison"]
    assert _QUOTE not in json.dumps(calls[0][1])
    assert _EXPLANATION not in json.dumps(calls)

    # 4. Revoking the grant between blind read-back and comparison stops stage 2 before sending source.
    replies[:] = [deepcopy(_READ_BACK), deepcopy(_COMPARISON)]
    calls.clear()

    def _revoke_after_first(config, role, prompt, payload, _max_tokens, _timeout):
        calls.append((role, payload))
        grant_state["granted"] = False
        return SimpleNamespace(output=replies.pop(0))

    monkeypatch.setattr(intake_fidelity, "complete_structured", _revoke_after_first)
    grant_state["granted"] = True
    with pytest.raises(intake_fidelity.FidelityError, match=r"^intakeFidelity[.]authorization_required$"):
        intake_fidelity.review(recorded.read, cloud_doc, public_intake=public_intake)
    assert len(calls) == 1
    assert _QUOTE not in json.dumps(calls)
