# User and Workspace Customization Files

Trellin manages user-authored workflow templates, plugin configurations, skills, and role prompts as plain, Git-friendly JSON files under a three-tier ownership and precedence hierarchy.

## Scope hierarchy and precedence

Precedence resolves from lowest to highest:

1. **`builtin`** — packaged, read-only defaults shipped with Trellin.
2. **`user`** — device-local customizations reusable across a researcher's projects, stored under the user settings directory (`<settings_dir>/customizations/`, or `RM_USER_CUSTOMIZATIONS_DIR`). Never modified by Trellin upgrades and never copied into another workspace's project backup.
3. **`project`** — workspace-scoped customizations stored under `<workspace>/customizations/`. Automatically included in `research backup-project` archives and restored by `research restore-project` (`#85` / `#411`).

When the same `(kind, id)` exists in multiple scopes, the highest enabled valid scope wins.

## Storage layout

Both `user` and `project` customization roots share the same plain-file layout:

```text
customizations/
  manifest.json
  workflow_templates/<id>.json
  plugin_configs/<id>.json
  skills/<id>.json
  prompts/<id>.json
```

All files validate against `research_multiplier/schemas/customization.schema.json`. Malformed files in `user` or `project` scope report actionable validation diagnostics and are skipped safely without blocking unrelated built-in or valid workflows.

## Reproducible run pinning (`B7`)

When a Squad run, delivery, or plugin execution uses a customization, `rm.pin_customization` records an append-only row in `rm.customization_pins` with the exact canonical JSON SHA-256 (`content_sha256`) and immutable snapshot. Editing the customization file on disk later never alters historical receipts, while subsequent runs pick up the updated digest.

## Privacy boundaries (`D4`) and upgrade safety

- Every customization declares `sensitivity`: `"public"` or `"restricted"` (default `"restricted"`).
- `customize export` omits `"restricted"` items unless `--include-restricted` is explicitly supplied.
- User-authored files remain untouched across Trellin or plugin upgrades; `customize validate --plugin-schema PLUGIN=VERSION` warns cleanly when an upgraded plugin expects a different `schema_version` without overwriting user files.

## CLI reference

```sh
research-multiplier --workspace PATH customize list
research-multiplier --workspace PATH customize inspect workflow_template proof-execution-review
research-multiplier --workspace PATH customize duplicate workflow_template proof-execution-review custom-proof --scope project
research-multiplier --workspace PATH customize validate --plugin-schema org.example.writer=2
research-multiplier --workspace PATH customize disable workflow_template custom-proof --scope project
research-multiplier --workspace PATH customize enable workflow_template custom-proof --scope project
research-multiplier --workspace PATH customize export pack.json --scope project
research-multiplier --workspace PATH customize import pack.json --scope project
```
