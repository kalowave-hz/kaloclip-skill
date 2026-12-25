"""`clip instagram|facebook ...` — publish a video asset as Reels (free)."""

from __future__ import annotations

import re
import time

from .. import api, render
from ..core import Command, Flag
from ..errors import ClipError, UsageError
from . import common
from .tiktok import MODES, SCHEDULE_MAX_DAYS, _publish_time

CAPTION_MAX = 2200
HASHTAG_MAX = 30
MENTION_MAX = 20
TERMINAL = ("SUCCESS", "FAIL", "CANCEL")
FB_SHORT_SCHEDULE_MS = 10 * 60 * 1000
_HASHTAG = re.compile(r"(^|\s)#\S+")
_MENTION = re.compile(r"(^|\s)@\S+")

PLATFORMS = {
    "instagram": {
        "base": "/instagram-publish",
        "label": "Instagram",
        "account": "Instagram professional account",
        "types": ("BUSINESS", "CREATOR"),
        "statuses": ("INIT", "PENDING_PUBLISH", "PUBLISHING", "SUCCESS", "FAIL", "CANCEL"),
        "asset_note": "video asset, ≤300MB",
    },
    "facebook": {
        "base": "/facebook-publish",
        "label": "Facebook",
        "account": "Facebook Page",
        "types": ("PAGE",),
        "statuses": ("INIT", "PENDING_PUBLISH", "SUCCESS", "FAIL", "CANCEL"),
        "asset_note": "MP4 video asset, 3-90s, ≤300MB",
    },
}


def _spec(platform: str) -> dict:
    return PLATFORMS[platform]


def _account_flag(platform: str) -> Flag:
    spec = _spec(platform)
    return Flag("--account", f"id of a publishable {spec['account']} from `clip {platform} accounts`",
                metavar="LINK_ID")


def _link(opts) -> int:
    common.need(opts, "--account")
    return common.asset_id(opts["account"], "--account")


def _record_id(value: str) -> int:
    return common.asset_id(value, "record_id")


def _schedule(value: str | None) -> int | None:
    if value is None:
        return None
    if not value.strip():
        raise UsageError("--schedule must not be empty",
                         ["omit --schedule to post now, or pass an ISO time like 2026-12-01T20:00+08:00"])
    return _publish_time(value)


def _future_ms(value) -> bool:
    try:
        return int(value) > int(time.time() * 1000)
    except (TypeError, ValueError):
        return False


def _fb_long_schedule(platform: str, when: int | None) -> bool:
    return platform == "facebook" and bool(when) and when > int(time.time() * 1000) + FB_SHORT_SCHEDULE_MS


FB_LONG_SCHEDULE_WARNING = (
    "A Facebook schedule more than 10 minutes ahead cannot be cancelled with "
    "`clip facebook cancel` after it is accepted"
)


def _caption(value: str | None) -> str | None:
    if value is None:
        return None
    caption = value.strip()
    if not caption:
        return None
    chars = len(caption)  # Python str length is Unicode code points, same as InstagramCaptionRule
    if chars > CAPTION_MAX:
        raise UsageError(f"--caption is {chars} characters; the limit is {CAPTION_MAX}")
    if len(_HASHTAG.findall(caption)) > HASHTAG_MAX:
        raise UsageError(f"--caption has more than {HASHTAG_MAX} hashtags")
    if len(_MENTION.findall(caption)) > MENTION_MAX:
        raise UsageError(f"--caption has more than {MENTION_MAX} mentions")
    return caption


def _can_publish(platform: str, account: dict) -> bool:
    if account.get("expired"):
        return False
    return account.get("accountUserType") in _spec(platform)["types"]


def auth(platform: str):
    def handler(cfg, opts, args):
        spec = _spec(platform)
        data = api.request(cfg, "POST", f"{spec['base']}/auth-url", retries=1) or {}
        if opts.get("json"):
            render.emit_json(data)
            return 0
        render.emit_detail(f"{platform}_auth", {"auth_url": data.get("authUrl")})
        render.emit_help([
            f"Give auth_url to the user to open in a browser and authorize their {spec['account']}; "
            "it is bound to this key's Kaloclip account",
            f"Once they are done, `clip {platform} accounts` shows it (can_publish must be true)",
        ])
        return 0
    return handler


def accounts(platform: str):
    def handler(cfg, opts, args):
        spec = _spec(platform)
        data = api.request(cfg, "GET", f"{spec['base']}/accounts") or []
        if opts.get("json"):
            render.emit_json(data)
            return 0
        rows = [{
            "link_id": a.get("id"), "name": a.get("accountName"), "type": a.get("accountUserType"),
            "expired": bool(a.get("expired")), "can_publish": _can_publish(platform, a),
        } for a in data if isinstance(a, dict)]
        if not rows:
            render.emit_empty("accounts", f"no {spec['label']} account linked", [
                f"Link one: `clip {platform} auth` and let the user open the URL",
            ])
            return 0
        render.emit_table("accounts", rows, ("link_id", "name", "type", "expired", "can_publish"))
        types = " or ".join(spec["types"])
        hints = [
            f"Publish with a row where type is {types} and can_publish is true: --account <link_id>",
            "can_publish is inferred from type and expiry; publish still fails if the account cannot post",
        ]
        if any(r["expired"] for r in rows):
            hints.append(f"expired accounts need authorizing again: `clip {platform} auth`")
        if not any(r["can_publish"] for r in rows):
            hints.append(f"No account can publish yet — authorize a {spec['account']} with `clip {platform} auth`")
        render.emit_help(hints)
        return 0
    return handler


def _record_row(platform: str, r: dict) -> dict:
    row = {
        "record_id": r.get("id"),
        "status": r.get("status"),
        "mode": r.get("publishMode"),
        "publish_time": common.ms_iso(r.get("publishTime")),
        "posted": common.ms_iso(r.get("postTime")),
        "permalink": r.get("permalink"),
        "video_id": r.get("videoId"),
        "fail_code": r.get("failCode"),
        "fail_reason": r.get("failReason"),
        "account": r.get("accountName"),
        "asset_id": r.get("assetId"),
        "caption": r.get("description"),
    }
    if platform == "facebook":
        row["deleted_on_platform"] = r.get("deletedOnPlatform")
    return common.compact(row)


def _record_hints(platform: str, r: dict) -> list[str]:
    rid, status = r.get("id"), r.get("status")
    if status == "SUCCESS":
        if (platform == "facebook" and r.get("publishMode") == "SCHEDULE"
                and _future_ms(r.get("publishTime"))):
            hints = [f"Scheduled for {common.ms_iso(r.get('publishTime'))} — the Page accepted the Reel; "
                     "it may still go live at that time"]
        else:
            hints = ["Posted — give permalink to the user"] if r.get("permalink") else [
                "Posted — permalink is not available yet; video_id identifies the post",
            ]
        if platform == "facebook" and r.get("deletedOnPlatform"):
            hints.append("This Reel was deleted on the Facebook Page")
        return hints
    if status == "FAIL":
        return [f"Not posted ({r.get('failCode') or 'no code'}) — tell the user the reason; after fixing it, "
                f"`clip {platform} publish` the asset again"]
    if status == "CANCEL":
        return ["Cancelled by the user; nothing was posted"]
    if status == "PENDING_PUBLISH":
        extra = ""
        if platform == "facebook":
            extra = " Facebook can cancel only while the record is still PENDING_PUBLISH."
        return [f"Scheduled for {common.ms_iso(r.get('publishTime'))} — cancel with "
                f"`clip {platform} cancel {rid}`.{extra}"]
    return [f"Still {status} — poll with `clip {platform} status {rid} --wait`; don't publish the asset again"]


def _emit_record(platform: str, r: dict, opts) -> int:
    if opts.get("json"):
        render.emit_json(r)
        return 0
    render.emit_detail("publish", _record_row(platform, r))
    render.emit_help(_record_hints(platform, r))
    return 0


def _get_record(platform: str, cfg, rid) -> dict:
    return api.request(cfg, "GET", f"{_spec(platform)['base']}/videos/result", params={"id": rid}) or {}


def _wait_record(platform: str, cfg, rid, timeout: int, *, sleep=time.sleep, clock=time.monotonic) -> dict:
    deadline = clock() + timeout
    while True:
        r = _get_record(platform, cfg, rid)
        if r.get("status") in TERMINAL or r.get("status") == "PENDING_PUBLISH" or clock() + common.POLL_SECONDS > deadline:
            return r
        sleep(common.POLL_SECONDS)


def status(platform: str):
    def handler(cfg, opts, args):
        rid = _record_id(args[0])
        if opts.get("wait"):
            return _emit_record(platform, _wait_record(platform, cfg, rid, int(opts.get("timeout") or common.WAIT_DEFAULT)),
                                opts)
        return _emit_record(platform, _get_record(platform, cfg, rid), opts)
    return handler


def records(platform: str):
    def handler(cfg, opts, args):
        spec = _spec(platform)
        page = opts.get("page") or 1
        for s in opts.get("status") or []:
            if s not in spec["statuses"]:
                raise UsageError(f"invalid --status '{s}'", [f"valid values: {', '.join(spec['statuses'])}"])
        params = {
            "assetId": common.asset_id(opts.get("asset"), "--asset"),
            "statuses": ",".join(opts.get("status") or []) or None,
            "publishMode": opts.get("mode"),
            "linkId": common.asset_id(opts.get("account"), "--account"),
            "pageNo": page,
            "pageSize": opts.get("page_size") or 20,
        }
        data = api.request(cfg, "GET", f"{spec['base']}/videos/page", params=params) or {}
        if opts.get("json"):
            render.emit_json(data)
            return 0
        items = [r for r in data.get("data") or [] if isinstance(r, dict)]
        if not items:
            render.emit_empty("publishes", f"page {page}, {data.get('total') or 0} in total",
                              [f"Publish a video asset with `clip {platform} publish`"])
            return 0
        rows = [_record_row(platform, r) for r in items]
        cols = ["record_id", "status", "mode", "publish_time", "account", "asset_id", "permalink", "fail_reason"]
        if platform == "facebook":
            cols.insert(-1, "deleted_on_platform")
        render.emit_table("publishes", rows, tuple(cols))
        hints = []
        total = data.get("total")
        if isinstance(total, int) and page * (data.get("pageSize") or params["pageSize"]) < total:
            hints.append(f"More: rerun with --page {page + 1}")
        hints.append(f"Details of one: `clip {platform} status <record_id>`")
        render.emit_help(hints)
        return 0
    return handler


def publish(platform: str):
    def handler(cfg, opts, args):
        spec = _spec(platform)
        common.need(opts, "--account", "--asset")
        caption = _caption(opts.get("caption"))
        when = _schedule(opts.get("schedule"))
        body = {
            "linkId": _link(opts),
            "assetId": common.asset_id(opts["asset"], "--asset"),
            "publishMode": "SCHEDULE" if when else "NOW",
            "isAiGenerated": not opts.get("no_ai_label"),
            **common.compact({"caption": caption, "publishTime": when}),
        }
        api.require_auth(cfg)
        if not opts.get("yes"):
            preview = {"method": "POST", "path": f"{spec['base']}/videos", "credits": 0, "body": body}
            help_lines = [
                f"Nothing was sent. This posts publicly on the user's {spec['label']} account — rerun with --yes only "
                "after the user has seen and agreed to this account, video, caption and time",
            ]
            if _fb_long_schedule(platform, when):
                preview["warning"] = FB_LONG_SCHEDULE_WARNING
                help_lines.append(FB_LONG_SCHEDULE_WARNING)
            if opts.get("json"):
                render.emit_json({"dry_run": preview})
                return 0
            render.emit_detail("dry_run", preview)
            render.emit_help(help_lines)
            return 0
        try:
            data = api.request(cfg, "POST", f"{spec['base']}/videos", body=body, retries=1) or {}
        except ClipError as e:
            if e.kind == "network":
                e.help_lines = [f"The outcome is unknown — find the record with `clip {platform} records --asset "
                                f"{body['assetId']}` before publishing again"]
            raise
        rid = data.get("id")
        if opts.get("wait") and rid is not None:
            try:
                return _emit_record(
                    platform, _wait_record(platform, cfg, rid, int(opts.get("timeout") or common.WAIT_DEFAULT)),
                    opts)
            except ClipError as e:
                e.help_lines = [
                    f"The publish was accepted as record {rid} — poll it with "
                    f"`clip {platform} status {rid} --wait`; don't publish the asset again",
                    *e.help_lines,
                ]
                raise
        if opts.get("json"):
            render.emit_json(data)
            return 0
        render.emit_detail("publish", {"record_id": rid, "status": data.get("status")})
        render.emit_help([f"Poll it: `clip {platform} status {rid} --wait`; don't publish the asset again meanwhile"])
        return 0
    return handler


def cancel(platform: str):
    def handler(cfg, opts, args):
        rid = _record_id(args[0])
        try:
            api.request(cfg, "POST", f"{_spec(platform)['base']}/videos/cancel", body={"id": rid}, retries=1)
        except ClipError as e:
            if platform == "facebook":
                e.help_lines = list(e.help_lines) + [
                    "Facebook can cancel only PENDING_PUBLISH. A schedule more than 10 minutes ahead is uploaded "
                    "immediately and cannot be cancelled with this command",
                ]
            raise
        return _emit_record(platform, _get_record(platform, cfg, rid), opts)
    return handler


def _record_cmd(path, summary, handler, flags=(), writes=False, example=None):
    return Command(path=path, summary=summary, handler=handler, flags=list(flags), positional="record_id",
                   pos_min=1, pos_max=1, examples=[example or f"clip {path} 3001"], writes=writes)


def _commands(platform: str) -> list[Command]:
    spec = _spec(platform)
    label = spec["label"]
    return [
        Command(
            path=f"{platform} auth",
            summary=f"Link a {spec['account']}: a URL for the user to open and authorize (free)",
            handler=auth(platform),
            examples=[f"clip {platform} auth"],
        ),
        Command(
            path=f"{platform} accounts",
            summary=f"{label} accounts linked to the Kaloclip account; link_id is --account (free)",
            handler=accounts(platform),
            examples=[f"clip {platform} accounts"],
        ),
        Command(
            path=f"{platform} publish",
            summary=(f"Post a video asset as a {label} Reel (free; public — dry run unless --yes)"
                     + ("; a schedule more than 10 minutes ahead cannot be cancelled after it is accepted"
                        if platform == "facebook" else "")),
            handler=publish(platform),
            flags=[
                _account_flag(platform),
                Flag("--asset", f"{spec['asset_note']} (`clip asset list --type VID`, or a finished video job's userAssetId)",
                     metavar="ID"),
                Flag("--caption", f"post caption, optional, ≤{CAPTION_MAX} chars, ≤{HASHTAG_MAX} hashtags, "
                     f"≤{MENTION_MAX} mentions", metavar="TEXT"),
                Flag("--schedule", f"post later instead of now: ISO time (no zone = local) or epoch ms, "
                     f"≤{SCHEDULE_MAX_DAYS} days ahead", metavar="TIME"),
                Flag("--no-ai-label", "don't tag the post as AI-generated (only for the user's own footage)",
                     kind="flag", default=False),
                Flag("--yes", "really publish; without --yes the request is only printed", kind="flag", default=False),
                *common.wait_flags(),
            ],
            examples=[f"clip {platform} publish --account 1001 --asset 2001 --caption 'New reel'"],
            writes=True,
        ),
        _record_cmd(f"{platform} status", f"State of one {label} publish: status, permalink (free)",
                    status(platform), common.wait_flags(), example=f"clip {platform} status 3001 --wait"),
        Command(
            path=f"{platform} records",
            summary=f"{label} publish history, newest first (free)",
            handler=records(platform),
            flags=[
                Flag("--asset", "only this video asset", metavar="ID"),
                Flag("--status", "filter by status (repeat): " + "|".join(spec["statuses"]), kind="multi", default=[],
                     metavar="STATUS"),
                Flag("--mode", "NOW | SCHEDULE", choices=MODES, metavar="MODE"),
                _account_flag(platform),
                Flag("--page", "page number, from 1", kind="int", default=1, min=1, metavar="N"),
                Flag("--page-size", "rows per page (max 100)", kind="int", default=20, min=1, max=100, metavar="N"),
            ],
            examples=[f"clip {platform} records", f"clip {platform} records --asset 2001"],
        ),
        _record_cmd(f"{platform} cancel", "Cancel a scheduled publish that hasn't been posted yet",
                    cancel(platform), example=f"clip {platform} cancel 3001"),
    ]


COMMANDS = _commands("instagram") + _commands("facebook")
