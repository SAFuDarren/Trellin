# SPDX-License-Identifier: Apache-2.0
"""Shared pytest fixtures for source-checkout test runs."""

from __future__ import annotations

from importlib.resources import files
import os

import pytest


@pytest.fixture(scope="session", autouse=True)
def _workbench_app_assets_for_source_checkout(tmp_path_factory):
    """Supply minimal static assets only when running pure-Python tests on an unbuilt source tree.

    Installed wheels and built checkouts already contain `research_multiplier/workbench/app/index.html`
    and use their real Vite build untouched.
    """
    if os.environ.get("RM_WORKBENCH_APP_DIR", "").strip():
        yield
        return
    packaged_index = files("research_multiplier.workbench").joinpath("app").joinpath("index.html")
    if packaged_index.is_file():
        yield
        return

    app_dir = tmp_path_factory.mktemp("workbench-app")
    assets_dir = app_dir / "assets"
    assets_dir.mkdir()
    (app_dir / "index.html").write_text(
        '<!doctype html><html><head><link rel="stylesheet" href="/assets/index.css"></head>'
        '<body><div id="root"></div><script type="module" src="/assets/index.js"></script></body></html>\n',
        encoding="utf-8",
    )
    (assets_dir / "index.js").write_text("export {};\n", encoding="utf-8")
    (assets_dir / "index.css").write_text(":root {}\n", encoding="utf-8")

    previous = os.environ.get("RM_WORKBENCH_APP_DIR")
    os.environ["RM_WORKBENCH_APP_DIR"] = str(app_dir)
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("RM_WORKBENCH_APP_DIR", None)
        else:
            os.environ["RM_WORKBENCH_APP_DIR"] = previous
