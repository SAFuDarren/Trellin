# SPDX-License-Identifier: Apache-2.0
"""CLI commands for managing user and workspace customization files (#464)."""

from __future__ import annotations

import json
from pathlib import Path

from research_multiplier.workflows import customizations

from ._command import register
from ._output import json_default as _encode


def add_commands(commands):
    group = commands.add_parser(
        "customize",
        help="List, inspect, validate, duplicate, enable/disable, export, and import customization files.",
    )
    group.set_defaults(_handler=run)
    actions = group.add_subparsers(dest="customize_action", required=True)

    ls_cmd = register(
        actions, "list", roles=(), workspace=False, help="List effective customizations and validation status."
    )
    ls_cmd.add_argument("--kind", choices=customizations.KINDS)
    ls_cmd.add_argument("--scope", choices=customizations.SCOPES)

    inspect_cmd = register(
        actions, "inspect", roles=(), workspace=False, help="Inspect one customization by kind and ID."
    )
    inspect_cmd.add_argument("kind", choices=customizations.KINDS)
    inspect_cmd.add_argument("id")
    inspect_cmd.add_argument("--scope", choices=customizations.SCOPES)

    val_cmd = register(
        actions, "validate", roles=(), workspace=False, help="Validate user and project customization files."
    )
    val_cmd.add_argument(
        "--plugin-schema",
        action="append",
        default=[],
        metavar="PLUGIN=VERSION",
        help="Check plugin_config files against an installed plugin config schema version.",
    )

    dup_cmd = register(
        actions, "duplicate", roles=(), workspace=False, help="Duplicate a built-in default into user or project scope."
    )
    dup_cmd.add_argument("kind", choices=customizations.KINDS)
    dup_cmd.add_argument("builtin_id")
    dup_cmd.add_argument("new_id")
    dup_cmd.add_argument("--scope", choices=customizations.WRITABLE_SCOPES, default="project")

    enable_cmd = register(actions, "enable", roles=(), workspace=False, help="Enable a customization override.")
    enable_cmd.add_argument("kind", choices=customizations.KINDS)
    enable_cmd.add_argument("id")
    enable_cmd.add_argument("--scope", choices=customizations.WRITABLE_SCOPES, default="project")

    disable_cmd = register(actions, "disable", roles=(), workspace=False, help="Disable a customization override.")
    disable_cmd.add_argument("kind", choices=customizations.KINDS)
    disable_cmd.add_argument("id")
    disable_cmd.add_argument("--scope", choices=customizations.WRITABLE_SCOPES, default="project")

    exp_cmd = register(
        actions, "export", roles=(), workspace=False, help="Export validated customizations to a portable pack."
    )
    exp_cmd.add_argument("destination", type=Path)
    exp_cmd.add_argument("--scope", choices=customizations.WRITABLE_SCOPES, default="project")
    exp_cmd.add_argument(
        "--include-restricted",
        action="store_true",
        help="Explicitly authorize including restricted (private) customizations in the exported pack.",
    )

    imp_cmd = register(actions, "import", roles=(), workspace=False, help="Validate and import a customization pack.")
    imp_cmd.add_argument("source", type=Path)
    imp_cmd.add_argument("--scope", choices=customizations.WRITABLE_SCOPES, default="project")
    imp_cmd.add_argument("--overwrite", action="store_true")


def _parse_plugin_schemas(values: list[str]) -> dict[str, int]:
    result: dict[str, int] = {}
    for entry in values:
        name, sep, version = entry.partition("=")
        if not sep or not name.strip() or not version.isdigit() or int(version) < 1:
            raise ValueError(f"Expected PLUGIN=POSITIVE_INT for --plugin-schema, got {entry!r}.")
        result[name.strip()] = int(version)
    return result


def run(args):
    action = args.customize_action
    if action == "list":
        result = customizations.list_customizations(kind=args.kind, scope=args.scope)
    elif action == "inspect":
        result = customizations.inspect_customization(args.kind, args.id, scope=args.scope)
    elif action == "validate":
        versions = _parse_plugin_schemas(args.plugin_schema)
        listing = customizations.list_customizations(plugin_schema_versions=versions)
        result = {
            "valid": not listing["diagnostics"],
            "checked": len(listing["all"]),
            "diagnostics": listing["diagnostics"],
            "warnings": listing["warnings"],
        }
    elif action == "duplicate":
        result = customizations.duplicate_builtin(args.kind, args.builtin_id, args.new_id, scope=args.scope)
    elif action == "enable":
        result = customizations.set_enabled(args.kind, args.id, True, scope=args.scope)
    elif action == "disable":
        result = customizations.set_enabled(args.kind, args.id, False, scope=args.scope)
    elif action == "export":
        result = customizations.export_pack(
            args.destination, scope=args.scope, include_restricted=args.include_restricted
        )
    else:
        result = customizations.import_pack(args.source, scope=args.scope, overwrite=args.overwrite)
    print(json.dumps(result, indent=2, ensure_ascii=False, default=_encode))
    if action == "validate" and not result["valid"]:
        return 1
    return 0
