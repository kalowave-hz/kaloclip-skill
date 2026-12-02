"""Upgrade notice: compare __version__ against the newest tag on GitHub.

Never blocks a command. The foreground run only reads the cache written by a
previous run and, when that cache is stale, detaches a child process to refresh
it. Two independent 1h debounces live in the cache: `checked_at` throttles the
GitHub request (bumped even when it fails, so a broken network does not retry on
every invocation) and `notified_at` throttles the banner.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from . import __version__
from .config import Config, config_path

REPO = "kalowave-hz/kaloclip-skill"
TAGS_URL = f"https://api.github.com/repos/{REPO}/tags?per_page=20"
RAW_VERSION_URL = f"https://raw.githubusercontent.com/{REPO}/main/skills/kaloclip/scripts/kaloclip/__init__.py"
CHANGELOG_URL = f"https://raw.githubusercontent.com/{REPO}/main/CHANGELOG.md"
UPGRADE_CMD = f"npx skills add {REPO}"
UPGRADE_CMD_GLOBAL = f"npx skills add {REPO} -g"
DEFAULT_INTERVAL = 3600.0
SYNC_TIMEOUT = 3.0
_TAG_RE = re.compile(r"^v?(\d+(?:\.\d+)*)$")
_CHANGELOG_HEADING_RE = re.compile(r"^##\s+\[?v?(\d+(?:\.\d+)*)\]?")
_VERSION_LINE_RE = re.compile(r"""__version__\s*=\s*["']([^"']+)["']""")
_ENV_DISABLE = "KALOCLIP_NO_UPDATE_CHECK"
_ENV_INTERVAL = "KALOCLIP_UPDATE_INTERVAL"
_GLOBAL_SKILL_DIRS = (".claude", ".cursor", ".agents", ".codex", ".config")


def is_global_install(path: Path | None = None) -> bool:
    """Best-effort check for whether this skill lives in a user-global directory."""
    resolved = (path or Path(__file__)).resolve()
    home = Path.home().resolve()
    try:
        rel = resolved.relative_to(home)
    except ValueError:
        return False
    return bool(rel.parts) and rel.parts[0] in _GLOBAL_SKILL_DIRS


def upgrade_command(path: Path | None = None) -> str:
    return UPGRADE_CMD_GLOBAL if is_global_install(path) else UPGRADE_CMD


def state_path() -> Path:
    return config_path().parent / "update-check-clip.json"


def parse_version(tag: str) -> tuple[int, ...] | None:
    """`v1.2.3` -> (1, 2, 3). Prerelease and non-numeric tags are ignored."""
    m = _TAG_RE.match((tag or "").strip())
    return tuple(int(p) for p in m.group(1).split(".")) if m else None


def _read_state() -> dict:
    try:
        with open(state_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_state(updates: dict) -> None:
    """Read-modify-write, atomically — a refresh child and the parent can race."""
    data = _read_state()
    data.update(updates)
    path = state_path()
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass


def _urlopen_json(url: str, timeout: float):
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/vnd.github+json", "User-Agent": f"clip/{__version__}"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def _urlopen_text(url: str, timeout: float) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": f"clip/{__version__}"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _fetch_raw_version(timeout: float) -> str | None:
    """Fallback that bypasses api.github.com's 60 req/hr unauthenticated limit."""
    match = _VERSION_LINE_RE.search(_urlopen_text(RAW_VERSION_URL, timeout))
    if not match:
        return None
    ver = match.group(1).strip()
    if not parse_version(ver):
        return None
    return ver if ver.startswith("v") else f"v{ver}"


def fetch_latest_tag(timeout: float = 5.0) -> str | None:
    """Newest numeric tag on GitHub, falling back to raw __init__.py if the API is rate-limited."""
    try:
        tags = _urlopen_json(TAGS_URL, timeout)
    except Exception:  # noqa: BLE001 - fall back before failing
        return _fetch_raw_version(timeout)
    if not isinstance(tags, list):
        return None
    best, best_key = None, None
    for tag in tags:
        name = tag.get("name") if isinstance(tag, dict) else None
        key = parse_version(name) if name else None
        if key and (best_key is None or key > best_key):
            best, best_key = name, key
    return best or _fetch_raw_version(timeout)


def parse_changelog(text: str) -> dict[tuple[int, ...], list[str]]:
    """`## 0.5.0` sections of `- ` bullets -> {(0, 5, 0): ["...", ...]}; wrapped lines are joined."""
    sections: dict[tuple[int, ...], list[str]] = {}
    notes: list[str] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#"):
            m = _CHANGELOG_HEADING_RE.match(line)
            notes = sections.setdefault(parse_version(m.group(1)), []) if m else None
        elif notes is None or not line:
            continue
        elif line.startswith(("- ", "* ")):
            notes.append(line[2:].strip())
        elif notes:
            notes[-1] += " " + line
    return sections


def changes_between(text: str, current: str, latest: str) -> list[str]:
    """Bullets for versions in (current, latest], newest first, as `v0.5.0: ...`."""
    cur, new = parse_version(current), parse_version(latest)
    if not cur or not new:
        return []
    sections = parse_changelog(text)
    out = []
    for key in sorted(sections, reverse=True):
        if cur < key <= new:
            ver = "v" + ".".join(map(str, key))
            out.extend(f"{ver}: {note}" for note in sections[key])
    return out


def fetch_changes(current: str, latest: str, timeout: float = SYNC_TIMEOUT) -> list[str] | None:
    """What changed between the two versions per CHANGELOG.md on main; None if unreachable."""
    try:
        return changes_between(_urlopen_text(CHANGELOG_URL, timeout), current, latest)
    except Exception:  # noqa: BLE001 - release notes are optional
        return None


def skip(version: str) -> None:
    """Silence the background notice for `version`; a newer release notifies again."""
    _write_state({"skipped": version})


def _is_skipped(state: dict, latest: str) -> bool:
    skipped = state.get("skipped")
    key = parse_version(skipped) if isinstance(skipped, str) else None
    return bool(key and key == parse_version(latest))


def refresh() -> None:
    """Child-process entry: hit GitHub and cache the result. Failures stay silent."""
    updates = {"checked_at": time.time()}
    try:
        latest = fetch_latest_tag()
        if latest:
            updates["latest"] = latest
    except Exception:  # noqa: BLE001,S110 - an upgrade check must fail silently
        pass
    _write_state(updates)


def _spawn_refresh() -> None:
    scripts_dir = str(Path(__file__).resolve().parent.parent)
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [scripts_dir, env.get("PYTHONPATH")]))
    env[_ENV_DISABLE] = "1"  # the child must not recurse
    subprocess.Popen(
        [sys.executable, "-m", "kaloclip.update"],
        cwd=scripts_dir,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _interval() -> float:
    try:
        return max(0.0, float(os.environ.get(_ENV_INTERVAL, DEFAULT_INTERVAL)))
    except ValueError:
        return DEFAULT_INTERVAL


def _enabled(cfg: Config) -> bool:
    if os.environ.get(_ENV_DISABLE, "").strip().lower() not in ("", "0", "false", "no"):
        return False
    return cfg.update_check


def _is_newer(latest: str | None) -> bool:
    key = parse_version(latest) if isinstance(latest, str) else None
    cur = parse_version(__version__)
    return bool(key and cur and key > cur)


def notice_line(latest: str) -> str:
    return (f"update[1]: clip {__version__} → {latest} available · {upgrade_command()}"
            " · `clip update` lists what's new")


def _outdated(latest: str, cmd: str, state: dict, cached: bool = False) -> dict:
    info: dict = {
        "current": __version__,
        "latest": latest,
        "update_available": True,
        "status": "outdated",
    }
    if cached:
        info["cached"] = True
    if _is_skipped(state, latest):
        info["skipped"] = True
    info["upgrade_command"] = cmd
    changes = fetch_changes(__version__, latest)
    if changes:
        info["changes"] = changes
    return info


def check_now(timeout: float = SYNC_TIMEOUT) -> dict:
    """Synchronously check GitHub for a newer tag and refresh the local cache.

    Never raises: network/rate-limit failures fall back to any cached newer tag
    or report `status: "unknown"`.
    """
    now = time.time()
    cmd = upgrade_command()
    try:
        latest = fetch_latest_tag(timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - explicit check still degrades cleanly
        state = _read_state()
        cached = state.get("latest")
        if _is_newer(cached):
            return _outdated(cached, cmd, state, cached=True)
        return {
            "current": __version__,
            "latest": None,
            "update_available": None,
            "status": "unknown",
            "reason": str(exc) or exc.__class__.__name__,
        }

    updates: dict = {"checked_at": now}
    if latest:
        updates["latest"] = latest
    outdated = _is_newer(latest)
    if outdated:
        updates["notified_at"] = now
    _write_state(updates)

    if outdated:
        return _outdated(latest, cmd, _read_state())
    return {
        "current": __version__,
        "latest": latest or __version__,
        "update_available": False,
        "status": "up_to_date",
    }


def check(cfg: Config, stream=None) -> str | None:
    """Print an upgrade notice to stderr if one is due; kick off a refresh if stale.

    Wrapped in a blanket except by the caller's contract: an upgrade hint must
    never turn a working query into a failure.
    """
    try:
        if not _enabled(cfg):
            return None
        state = _read_state()
        now, interval = time.time(), _interval()

        if now - float(state.get("checked_at") or 0) >= interval:
            # claim the slot before spawning so concurrent runs fire one child
            _write_state({"checked_at": now})
            _spawn_refresh()

        latest = state.get("latest")
        if not _is_newer(latest) or _is_skipped(state, latest):
            return None
        if now - float(state.get("notified_at") or 0) < interval:
            return None
        _write_state({"notified_at": now})
        line = notice_line(latest)
        print(line, file=stream or sys.stderr)
        return line
    except Exception:  # noqa: BLE001 - never let an upgrade hint break a query
        return None


if __name__ == "__main__":
    refresh()
