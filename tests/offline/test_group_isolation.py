# SPDX-License-Identifier: Apache-2.0
"""Offline unit tests for group workspace permission matrix, cursors, and CLI (#451)."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from research_multiplier.cli import build_parser
from research_multiplier.workflows import group_auth as ga, group_isolation as gi


pytestmark = pytest.mark.offline


def test_action_role_and_audience_matrix_complete():
    # Every (role, action, audience, is_author) tuple is checked exhaustively.
    for role in ga.ROLES:
        for audience in gi.AUDIENCES:
            for is_author in (False, True):
                # view
                if audience == "workspace":
                    expected_view = True
                elif audience == "reviewers":
                    expected_view = role in ("owner", "admin") or is_author
                else:
                    expected_view = role == "owner" or is_author
                assert gi.can_perform(role, "view", audience=audience, is_author=is_author) is expected_view

                # contribute
                assert gi.can_perform(role, "contribute", audience=audience, is_author=is_author) is (
                    role in ("owner", "admin", "member")
                )

                # review
                assert gi.can_perform(role, "review", audience=audience, is_author=is_author) is (
                    role in ("owner", "admin")
                )

    assert gi.can_perform("unknown", "view") is False
    assert gi.can_perform("owner", "delete") is False
    assert gi.can_perform("owner", "view", audience="public") is False


def test_keyset_cursor_round_trip_and_rejection():
    ts = datetime(2026, 6, 15, 12, 34, 56, 789000, tzinfo=timezone.utc)
    row_id = uuid4()
    encoded = gi._encode_cursor(ts, row_id)
    decoded_ts, decoded_id = gi._decode_cursor(encoded)
    assert decoded_ts == ts
    assert decoded_id == row_id

    for bad in ("", "not-valid-base64!!!", "e30"):
        with pytest.raises(ga.GroupAuthError) as exc:
            gi._decode_cursor(bad)
        assert exc.value.code == "request.invalid"


def test_group_import_project_cli_parser_registration():
    parser = build_parser()
    ws_id = uuid4()
    args = parser.parse_args(
        [
            "group",
            "import-project",
            "--session-token",
            "tok_demo",
            "--workspace-id",
            str(ws_id),
            "--source-dsn",
            "postgresql://example.invalid/source",
        ]
    )
    assert args.group_action == "import-project"
    assert args.workspace_id == ws_id
    assert args.source_dsn == "postgresql://example.invalid/source"
