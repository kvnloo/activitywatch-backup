"""The release job must publish bundles only, not the e2e reports it downloads."""

import os
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def _release_steps():
    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    return workflow["jobs"]["release"]["steps"]


def test_e2e_reports_are_not_release_assets(tmp_path):
    bundle = tmp_path / "dist/builds-tauri-macos/activitywatch-tauri-v1-macos.dmg"
    report = tmp_path / "dist/e2e-tier0-macos-tauri/activitywatch-tauri-v1-macos.dmg.json"
    for path in (bundle, report):
        path.parent.mkdir(parents=True)
        path.write_text("x")

    steps = _release_steps()
    uses = [step.get("uses", "") for step in steps]
    download = next(i for i, u in enumerate(uses) if "download-artifact" in u)
    publish = next(i for i, u in enumerate(uses) if "action-gh-release" in u)
    cleanup = [
        step["run"]
        for step in steps[download + 1 : publish]
        if step.get("name") == "Drop e2e test reports"
    ]
    assert len(cleanup) == 1
    subprocess.run(["bash", "-euo", "pipefail", "-c", cleanup[0]], cwd=tmp_path, check=True)

    patterns = steps[publish]["with"]["files"].split()
    published = {p for pattern in patterns for p in tmp_path.glob(pattern) if p.is_file()}
    assert published == {bundle}


def test_tagged_e2e_version_matches_each_bundled_server():
    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    steps = workflow["jobs"]["e2e-tier0"]["steps"]
    run = next(step["run"] for step in steps if "version=()" in step.get("run", ""))
    version_script = "version=()" + run.split("version=()", 1)[1].split("status=0", 1)[0]
    for tag in ("v0.14.3", "v0.14.0b5-research"):
        for app in ("qt", "tauri"):
            result = subprocess.run(
                ["bash", "-euc", version_script + '\nprintf "%s\\n" "${version[@]}"'],
                env={"GITHUB_REF": f"refs/tags/{tag}", "GITHUB_REF_NAME": tag, "APP": app},
                capture_output=True, text=True, check=True,
            )
            expected = tag.removesuffix("-research") if app == "qt" else tag
            assert result.stdout.splitlines() == ["--expect-version", expected]


def test_extension_fetch_is_limited_to_linux_x64():
    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    steps = workflow["jobs"]["e2e-tier0"]["steps"]
    fetch = next(step for step in steps if step.get("name", "").startswith("Fetch the browser extension"))
    assert "runner.os == 'Linux'" in fetch["if"]
    assert "runner.arch == 'X64'" in fetch["if"]


def test_extension_browser_log_is_uploaded():
    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    steps = workflow["jobs"]["e2e-tier0"]["steps"]
    upload = next(step for step in steps if step.get("name") == "Upload E2E reports and logs")
    assert "e2e/*/browser-output.log" in upload["with"]["path"].splitlines()


def test_linux_qt_selects_zip_and_both_appimage_flavours(tmp_path):
    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    steps = workflow["jobs"]["e2e-tier0"]["steps"]
    boot = next(step["run"] for step in steps if step.get("name") == "Boot each bundle")
    selection = boot.split('if [[ ! -s e2e-artifacts.txt', 1)[0]
    names = [
        "activitywatch-v1-linux-x86_64.zip",
        "activitywatch-linux-x86_64.AppImage",
        "activitywatch-linux-x86_64-manylinux_2_28.AppImage",
        "activitywatch-tauri-v1-linux-x86_64.AppImage",
    ]
    dist = tmp_path / "dist"
    dist.mkdir()
    for name in names:
        (dist / name).write_bytes(b"")
    subprocess.run(
        ["bash", "-euo", "pipefail", "-c", selection], cwd=tmp_path,
        env={"APP": "qt", "RUNNER_OS": "Linux"}, check=True,
    )
    assert set((tmp_path / "e2e-artifacts.txt").read_text().splitlines()) == {
        f"dist/{name}" for name in names[:3]
    }


def test_linux_qt_bundle_legs_require_a_tray():
    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    steps = workflow["jobs"]["e2e-tier0"]["steps"]
    display = next(
        s["run"] for s in steps if s.get("name") == "Install a virtual display"
    )
    assert "openbox stalonetray" in display
    assert display.index("DISPLAY=:99 openbox") < display.index(
        "DISPLAY=:99 stalonetray"
    )
    assert 'kill -0 "$tray_pid"' in display
    boot = next(s["run"] for s in steps if s.get("name") == "Boot each bundle")
    # Execute the caller's actual Bash array setup for PR and Tier 1 legs.
    # Tray validation is separate from Tier 1: even Tier 0 installer legs
    # must initialize the tray, and it must not enable extension driving.
    assert '${tray[@]+"${tray[@]}"}' in boot
    setup = boot[boot.index("tray=()") : boot.index("# On a tag every bundled server")]
    for event, ref in [
        ("pull_request", "refs/pull/1/merge"),
        ("schedule", "refs/heads/master"),
        ("push", "refs/tags/v0.14.4"),
    ]:
        for os_name, app in [
            ("Linux", "qt"),
            ("Linux", "tauri"),
            ("Windows", "qt"),
            ("macOS", "qt"),
        ]:
            env = dict(
                os.environ,
                GITHUB_EVENT_NAME=event,
                GITHUB_REF=ref,
                RUNNER_OS=os_name,
                APP=app,
            )
            result = subprocess.run(
                ["bash", "-c", setup + '\nprintf "%s\\n" "${tray[@]}"'],
                env=env,
                text=True,
                capture_output=True,
                check=True,
            )
            assert ("--require-qt-tray" in result.stdout.splitlines()) == (
                os_name == "Linux" and app == "qt"
            )
