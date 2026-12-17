"""The install path the keel's conformance cannot reach: its scratch project has no browser app, so the entry
point refuses there, correctly, and never installs. These run it in the same scratch project with one.

Run with the keel importable: `uv run --project <keel> pytest tests`.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from slipwai.conformance.extension import scratch, snapshot

PACKAGE = Path(__file__).resolve().parents[1]
COMMIT = (PACKAGE / "UPSTREAM").read_text(encoding="utf-8").split()[1]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = scratch(tmp_path, "unslop", PACKAGE)
    (root / "apps/web").mkdir(parents=True)
    (root / "project.json").write_text(json.dumps(
        {"deployables": {"web": {"path": "apps/web", "capabilities": ["frontend"]}}}) + "\n", encoding="utf-8")
    return root


def run(root: Path, script: str = "init.py", **environment: str) -> subprocess.CompletedProcess:
    # No fetch unless a test asks for one: the suite must not reach npm's registry.
    env = {**os.environ, "SLIPWAI_INTEGRATION": "claude", "UNSLOP_FETCH": "0", **environment}
    return subprocess.run([sys.executable, str(root / "scripts/extensions/unslop" / script)],
                          capture_output=True, text=True, cwd=root, env=env, timeout=120, check=False)


def test_installs_the_skill_its_pictures_and_the_pointer(project: Path) -> None:
    done = run(project)
    assert done.returncode == 0, done.stderr
    skill = (project / "skills/unslop/SKILL.md").read_text(encoding="utf-8")
    assert "\ncapabilities: frontend\n---\n" in skill
    assert "Damir Sokolovsky" in skill
    assert "](tools/unslop/refs/story-dashboard-frames.webp)" in skill
    assert "](tools/unslop/refs/meadow-3d.webp)" in (project / "skills/unslop/references/refs.md").read_text()
    assert not list((project / "skills/unslop").rglob("*.webp"))
    assert len(list((project / "tools/unslop/refs").glob("*.webp"))) == 5
    assert "<!-- extension:unslop:begin -->" in (project / "AGENTS.md").read_text(encoding="utf-8")
    assert "unslop" in json.loads((project / ".slipwai/extensions.json").read_text())["extensions"]
    held = json.loads((project / "tools/unslop/installed.json").read_text())
    assert held["commit"] == COMMIT and "skills/unslop/SKILL.md" in held["files"]
    assert "Claude Code: .claude/skills/unslop/" in done.stdout


def test_reaches_the_harness_through_the_projection(project: Path) -> None:
    run(project)
    projected = project / ".claude/skills/unslop/SKILL.md"
    assert projected.is_file(), "make agents' projector did not carry the skill to Claude Code"
    assert (project / ".claude/skills/unslop/scripts/snapshot.mjs").is_file()


def test_twice_is_once(project: Path) -> None:
    run(project)
    first = snapshot(project)
    run(project)
    assert snapshot(project) == first


def test_a_hand_edit_is_kept_and_the_new_copy_waits_beside_it(project: Path) -> None:
    run(project)
    skill = project / "skills/unslop/SKILL.md"
    edited = skill.read_text(encoding="utf-8") + "\nOur own rule.\n"
    skill.write_text(edited, encoding="utf-8")
    done = run(project)
    assert skill.read_text(encoding="utf-8") == edited
    waiting = project / "tools/unslop/pending/skills/unslop/SKILL.md"
    assert waiting.is_file() and "Our own rule." not in waiting.read_text(encoding="utf-8")
    assert "skills/unslop/SKILL.md was edited by hand" in done.stdout
    after_edit = snapshot(project)
    run(project)
    assert snapshot(project) == after_edit
    skill.unlink()
    run(project)
    assert "Our own rule." not in skill.read_text(encoding="utf-8")
    assert not (project / "tools/unslop/pending").exists()


def test_a_file_already_there_before_any_install_is_a_persons(project: Path) -> None:
    mine = project / "skills/unslop/SKILL.md"
    mine.parent.mkdir(parents=True)
    mine.write_text("my own unslop\n", encoding="utf-8")
    run(project)
    assert mine.read_text(encoding="utf-8") == "my own unslop\n"
    assert (project / "tools/unslop/pending/skills/unslop/SKILL.md").is_file()


def test_with_nothing_on_path_it_installs_and_says_what_is_off(project: Path) -> None:
    done = run(project, PATH="")
    assert done.returncode == 0
    assert (project / "skills/unslop/SKILL.md").is_file()
    assert "`node` was not found" in done.stdout and "fetches the rest" in done.stdout


# Stands in for npm: writes what `npm install --prefix <dir> <packages>` would, and logs each call.
FAKE_NPM = """#!/bin/sh
echo "$@" >> "$FAKE_NPM_LOG"
prefix=""; while [ $# -gt 0 ]; do [ "$1" = --prefix ] && prefix="$2"; shift; done
mkdir -p "$prefix/node_modules/playwright" "$prefix/node_modules/ffmpeg-static"
echo '{"name":"playwright","version":"PLAYWRIGHT","main":"index.js"}' > "$prefix/node_modules/playwright/package.json"
echo 'module.exports = {};' > "$prefix/node_modules/playwright/index.js"
echo 'console.log("chromium " + process.argv.slice(2).join(" "))' > "$prefix/node_modules/playwright/cli.js"
echo '{"name":"ffmpeg-static","version":"FFMPEG"}' > "$prefix/node_modules/ffmpeg-static/package.json"
printf '#!/bin/sh\n' > "$prefix/node_modules/ffmpeg-static/ffmpeg"
"""


@pytest.mark.skipif(shutil.which("node") is None or sys.platform == "win32", reason="needs node and a POSIX shell")
def test_it_fetches_what_the_scripts_need_and_only_once(project: Path, tmp_path: Path) -> None:
    pins = (PACKAGE / "init.py").read_text(encoding="utf-8")
    playwright = pins.split('PLAYWRIGHT_VERSION = "')[1].split('"')[0]
    ffmpeg = pins.split('FFMPEG_STATIC_VERSION = "')[1].split('"')[0]
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    npm = bin_dir / "npm"
    npm.write_text(FAKE_NPM.replace("PLAYWRIGHT", playwright).replace("FFMPEG", ffmpeg), encoding="utf-8")
    npm.chmod(0o755)
    log = tmp_path / "npm.log"
    # The fake npm's shell tools, and node; never a directory that could hold a real ffmpeg or npm.
    path = os.pathsep.join([str(bin_dir), os.path.dirname(shutil.which("node") or ""), "/bin", "/usr/bin"])
    first = run(project, PATH=path, UNSLOP_FETCH="1", FAKE_NPM_LOG=str(log))
    assert first.returncode == 0, first.stderr
    assert f"Playwright {playwright}, its Chromium and ffmpeg are in tools/unslop/node_modules/" in first.stdout, first.stdout + (log.read_text() if log.exists() else "no npm call")
    assert "missing" not in first.stdout and "was not found" not in first.stdout, first.stdout
    assert f"playwright@{playwright}" in log.read_text() and f"ffmpeg-static@{ffmpeg}" in log.read_text()
    again = run(project, PATH=path, UNSLOP_FETCH="1", FAKE_NPM_LOG=str(log))
    assert again.returncode == 0, again.stderr
    assert len(log.read_text().splitlines()) == 1, "what is there at the pinned version is not fetched again"
    guidance = (project / "AGENTS.md").read_text(encoding="utf-8")
    assert "`NODE_PATH=tools/unslop/node_modules`" in guidance and "Never ask a person to install" in guidance


def test_a_reprojection_refreshes_the_block_and_installs_nothing(project: Path) -> None:
    done = run(project, SLIPWAI_POINT="project")
    assert done.returncode == 0
    assert not (project / "skills/unslop").exists()
    assert "extension:unslop" not in (project / "AGENTS.md").read_text(encoding="utf-8")
    run(project)
    agents = project / "AGENTS.md"
    agents.write_text(agents.read_text(encoding="utf-8").replace("## unslop", "## unslop, stale"), encoding="utf-8")
    run(project, SLIPWAI_POINT="project")
    text = agents.read_text(encoding="utf-8")
    assert "## unslop\n" in text and "stale" not in text and text.count("extension:unslop:begin") == 1


def test_no_browser_app_is_refused_with_the_way_on(project: Path) -> None:
    (project / "project.json").write_text("{}\n", encoding="utf-8")
    done = run(project)
    assert done.returncode == 0
    assert "slipwai add-frontend web" in done.stderr
    assert not (project / "skills/unslop").exists()


def test_the_check(project: Path) -> None:
    (project / ".slipwai").mkdir(exist_ok=True)
    (project / ".slipwai/extensions.json").write_text(json.dumps({"schemaVersion": 1, "extensions": ["unslop"]}))
    assert run(project, "hooks/check.py").returncode == 0
    assert run(project, "hooks/check.py", UNSLOP_REQUIRE="1").returncode == 1
    run(project)
    passed = run(project, "hooks/check.py")
    assert passed.returncode == 0 and COMMIT[:7] in passed.stdout
    record = project / "tools/unslop/installed.json"
    held = json.loads(record.read_text())
    record.write_text(json.dumps({**held, "commit": "0" * 40}))
    stale = run(project, "hooks/check.py")
    assert stale.returncode == 1 and "--extension unslop" in stale.stderr
    record.write_text(json.dumps(held))
    (project / "tools/unslop/refs/meadow-3d.webp").unlink()
    assert run(project, "hooks/check.py").returncode == 1
