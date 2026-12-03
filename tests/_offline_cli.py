# SPDX-License-Identifier: Apache-2.0
"""Run the branch CLI against fixture commands and an empty GitHub configuration."""

import os
import shutil
import sys


def install_fake_gh(tmp_path, monkeypatch, source, *, with_git=False):
    commands = tmp_path / "fixture commands"
    commands.mkdir()
    if with_git:
        git = shutil.which("git")
        assert git is not None, "Git is required for the branch inventory fixture"
        (commands / "git").symlink_to(git)
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
        monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

    # Resolve Python through the private PATH even when the interpreter path contains spaces.
    (commands / "python").symlink_to(sys.executable)
    gh = commands / "gh"
    gh.write_text("#!/usr/bin/env python\n" + source, encoding="utf-8")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", str(commands))
    monkeypatch.setenv("GH_CONFIG_DIR", str(tmp_path / "gh-config"))
    for token in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"):
        monkeypatch.delenv(token, raising=False)
    return gh
