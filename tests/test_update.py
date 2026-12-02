"""Tests for background and synchronous update checks."""

from __future__ import annotations

import json
import urllib.error
from pathlib import Path

import pytest

from kaloclip import config, update
from kaloclip.cli import main


@pytest.fixture
def isolated_cfg(monkeypatch, tmp_path):
    monkeypatch.delenv("KALODATA_API_KEY", raising=False)
    monkeypatch.delenv("KALOCLIP_NO_UPDATE_CHECK", raising=False)
    monkeypatch.delenv("KALOCLIP_UPDATE_CHECK", raising=False)
    monkeypatch.delenv("KALOCLIP_UPDATE_INTERVAL", raising=False)
    monkeypatch.setenv("KALODATA_CONFIG_DIR", str(tmp_path / "cfg"))
    return tmp_path / "cfg"


@pytest.mark.parametrize("raw,expected", [
    ("v0.5.0", (0, 5, 0)),
    ("0.4.1", (0, 4, 1)),
    ("v1.2.3.4", (1, 2, 3, 4)),
    ("v0.5.0-rc1", None),
    ("latest", None),
    ("", None),
])
def test_parse_version(raw, expected):
    assert update.parse_version(raw) == expected


def test_upgrade_command_detects_global_and_project_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    global_file = tmp_path / ".claude" / "skills" / "kaloclip" / "scripts" / "kaloclip" / "update.py"
    project_file = tmp_path / "work" / "repo" / "skills" / "kaloclip" / "scripts" / "kaloclip" / "update.py"
    assert update.is_global_install(global_file) is True
    assert update.upgrade_command(global_file) == update.UPGRADE_CMD_GLOBAL
    assert update.is_global_install(project_file) is False
    assert update.upgrade_command(project_file) == update.UPGRADE_CMD


def test_clip_update_outdated_toon_and_json(capsys, isolated_cfg, monkeypatch):
    monkeypatch.setattr(update, "__version__", "0.4.1")
    monkeypatch.setattr(update, "fetch_latest_tag", lambda timeout=3.0: "v0.5.0")
    monkeypatch.setattr(update, "fetch_changes", lambda *a, **k: None)

    # Works without an API key and skips the background stderr notice.
    code = main(["update"])
    captured = capsys.readouterr()
    assert code == 0
    assert captured.err == ""
    assert "current: 0.4.1" in captured.out
    assert "latest: v0.5.0" in captured.out
    assert "update_available: true" in captured.out
    assert "status: outdated" in captured.out
    assert "npx skills add kalowave-hz/kaloclip-skill" in captured.out

    # Local cache was refreshed with latest and notified_at.
    cached = json.loads(update.state_path().read_text(encoding="utf-8"))
    assert cached["latest"] == "v0.5.0"
    assert cached["checked_at"] > 0 and cached["notified_at"] > 0

    code = main(["update", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert code == 0
    assert data["current"] == "0.4.1"
    assert data["latest"] == "v0.5.0"
    assert data["update_available"] is True
    assert data["status"] == "outdated"


def test_clip_update_up_to_date(capsys, isolated_cfg, monkeypatch):
    monkeypatch.setattr(update, "__version__", "0.5.0")
    monkeypatch.setattr(update, "fetch_latest_tag", lambda timeout=3.0: "v0.5.0")

    code = main(["update", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert code == 0
    assert data == {
        "current": "0.5.0",
        "latest": "v0.5.0",
        "update_available": False,
        "status": "up_to_date",
    }


def test_clip_update_network_failure_degrades_cleanly(capsys, isolated_cfg, monkeypatch):
    monkeypatch.setattr(update, "__version__", "0.4.1")

    def boom(timeout=3.0):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(update, "fetch_latest_tag", boom)

    code = main(["update"])
    out = capsys.readouterr().out
    assert code == 0
    assert "status: unknown" in out
    assert "Could not reach GitHub" in out

    # Falls back to a cached newer version if one is already known.
    update._write_state({"latest": "v0.6.0", "checked_at": 1.0})
    code = main(["update", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert code == 0
    assert data["status"] == "outdated"
    assert data["latest"] == "v0.6.0"
    assert data["cached"] is True


def test_background_check_notifies_once_per_interval(capsys, isolated_cfg, monkeypatch):
    monkeypatch.setattr(update, "__version__", "0.4.1")
    spawned = []
    monkeypatch.setattr(update, "_spawn_refresh", lambda: spawned.append(True))
    update._write_state({"checked_at": 1e12, "latest": "v0.5.0"})

    cfg = config.load()
    line1 = update.check(cfg)
    err1 = capsys.readouterr().err
    assert line1 is not None and "0.4.1 → v0.5.0" in err1
    assert spawned == []

    # Within the debounce interval, no duplicate notice is emitted.
    line2 = update.check(cfg)
    assert line2 is None
    assert capsys.readouterr().err == ""


def test_background_check_respects_disable_env(capsys, isolated_cfg, monkeypatch):
    monkeypatch.setattr(update, "__version__", "0.4.1")
    monkeypatch.setenv("KALOCLIP_NO_UPDATE_CHECK", "1")
    update._write_state({"checked_at": 1e12, "latest": "v0.5.0"})

    assert update.check(config.load()) is None
    assert capsys.readouterr().err == ""


def test_fetch_latest_tag_falls_back_to_raw_on_api_rate_limit(monkeypatch):
    def rate_limited(url, timeout):
        raise urllib.error.HTTPError(url, 403, "rate limit exceeded", {}, None)

    monkeypatch.setattr(update, "_urlopen_json", rate_limited)
    monkeypatch.setattr(update, "_urlopen_text", lambda url, timeout: '__version__ = "0.5.2"\n')

    assert update.fetch_latest_tag() == "v0.5.2"


CHANGELOG = """# Changelog

## 0.6.0

- Adds X.
- Long change that wraps
  onto a second line.

## 0.5.1

- Fixes Y.

## 0.5.0

- Old thing.
"""


def test_changes_between_lists_newer_versions_only():
    assert update.changes_between(CHANGELOG, "0.5.0", "v0.6.0") == [
        "v0.6.0: Adds X.",
        "v0.6.0: Long change that wraps onto a second line.",
        "v0.5.1: Fixes Y.",
    ]
    assert update.changes_between(CHANGELOG, "0.5.1", "v0.5.1") == []


def test_clip_update_shows_changes(capsys, isolated_cfg, monkeypatch):
    monkeypatch.setattr(update, "__version__", "0.5.0")
    monkeypatch.setattr(update, "fetch_latest_tag", lambda timeout=3.0: "v0.6.0")
    monkeypatch.setattr(update, "_urlopen_text", lambda url, timeout: CHANGELOG)

    assert main(["update"]) == 0
    out = capsys.readouterr().out
    assert "changes[3]:" in out
    assert "  v0.6.0: Adds X." in out
    assert "clip update --skip" in out

    assert main(["update", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["changes"][-1] == "v0.5.1: Fixes Y."


def test_clip_update_without_changelog_still_reports(capsys, isolated_cfg, monkeypatch):
    monkeypatch.setattr(update, "__version__", "0.5.0")
    monkeypatch.setattr(update, "fetch_latest_tag", lambda timeout=3.0: "v0.6.0")

    def boom(url, timeout):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(update, "_urlopen_text", boom)
    assert main(["update", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["status"] == "outdated" and "changes" not in data


def test_skip_mutes_notice_until_newer_release(capsys, isolated_cfg, monkeypatch):
    monkeypatch.setattr(update, "__version__", "0.5.0")
    monkeypatch.setattr(update, "fetch_latest_tag", lambda timeout=3.0: "v0.6.0")
    monkeypatch.setattr(update, "_urlopen_text", lambda url, timeout: CHANGELOG)
    monkeypatch.setattr(update, "_spawn_refresh", lambda: None)

    assert main(["update", "--skip", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["skipped"] is True

    cfg = config.load()
    update._write_state({"checked_at": 1e12, "notified_at": 0})
    assert update.check(cfg) is None

    update._write_state({"latest": "v0.7.0"})
    line = update.check(cfg)
    assert line is not None and "v0.7.0" in line


def test_skip_without_update_is_usage_error(capsys, isolated_cfg, monkeypatch):
    monkeypatch.setattr(update, "__version__", "0.6.0")
    monkeypatch.setattr(update, "fetch_latest_tag", lambda timeout=3.0: "v0.6.0")
    assert main(["update", "--skip"]) == 2
