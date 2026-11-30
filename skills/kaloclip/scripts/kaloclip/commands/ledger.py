"""`clip credit job|ledger`, `clip job list|key` — read-only reconciliation (free)."""

from __future__ import annotations

import datetime

from .. import api, render
from ..core import Command, Flag
from ..errors import UsageError
from . import common

LEDGER_MAX_DAYS = 31
BUSINESSES = ("VIDEO", "SCRIPT", "SCRIPT_ANALYSIS")


def _ms(value: str, end: bool) -> int:
    """YYYY-MM-DD (UTC day start; end = next day start) | ISO datetime | epoch ms."""
    v = value.strip()
    if v.isdigit():
        return int(v)
    try:
        if len(v) == 10:
            day = datetime.date.fromisoformat(v)
            if end:
                day += datetime.timedelta(days=1)
            dt = datetime.datetime(day.year, day.month, day.day, tzinfo=datetime.timezone.utc)
        else:
            dt = datetime.datetime.fromisoformat(v.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        raise UsageError(f"not a date/time: '{value}'", ["use YYYY-MM-DD, 2026-11-30T09:40:00Z or epoch ms"]) from None
    return int(dt.timestamp() * 1000)


def job_credit(cfg, opts, args):
    job_id = common.job_id_arg(args[0])
    data = api.request(cfg, "GET", "/jobs/credit", params={"jobId": job_id}) or {}
    if opts.get("json"):
        render.emit_json(data)
        return 0
    render.emit_detail("job_credit", common.compact({
        "job_id": data.get("jobId"),
        "type": data.get("jobType"),
        "resource_id": data.get("resourceId"),
        "state": data.get("state"),
        "quoted": data.get("quotedCredits"),
        "debited": data.get("debitedCredits"),
        "refunded": data.get("refundedCredits"),
        "net": data.get("netCredits"),
        "retries": data.get("retryCount"),
        "complete": data.get("complete"),
    }))
    rows = [{"id": e.get("id"), "change": e.get("changeType"), "credits": e.get("credits"),
             "source_id": e.get("sourceId"), "at": common.ms_iso(e.get("gmtCreated"))}
            for e in data.get("entries") or []]
    if rows:
        render.emit_table("entries", rows, ("id", "change", "credits", "source_id", "at"))
    hints = []
    if data.get("complete") is False:
        hints.append("Ledger rows were truncated or of an unexpected type — reconcile with `clip credit ledger`")
    quoted, net = data.get("quotedCredits"), data.get("netCredits")
    if quoted is not None and net is not None and float(quoted) != float(net) and data.get("state") == "completed":
        hints.append("Net charge differs from the quote — a retry or refund is in the entries above")
    if hints:
        render.emit_help(hints)
    return 0


def ledger(cfg, opts, args):
    if not opts.get("from"):
        raise UsageError("--from is required", ["example: clip credit ledger --from 2026-11-30 --to 2026-11-30"])
    start = _ms(opts["from"], end=False)
    stop = _ms(opts.get("to") or opts["from"], end=True)
    if stop <= start:
        raise UsageError("--to must be after --from")
    if stop - start > LEDGER_MAX_DAYS * 86_400_000:
        raise UsageError(f"window is at most {LEDGER_MAX_DAYS} days")
    data = api.request(cfg, "GET", "/credits/ledger", params={"from": start, "to": stop}) or {}
    if opts.get("json"):
        render.emit_json(data)
        return 0
    entries = data.get("entries") or []
    window = f"{common.ms_iso(start)}~{common.ms_iso(stop)}"
    if not entries:
        render.emit_empty("credit_ledger", window, ["No Kaloclip credit movements in this window"])
        return 0
    rows = [{"at": common.ms_iso(e.get("gmtCreated")), "change": e.get("changeType"), "credits": e.get("credits"),
             "source_id": e.get("sourceId"), "type": e.get("sourceType")} for e in entries]
    render.emit_table("credit_ledger", rows, ("at", "change", "credits", "source_id", "type"))
    total = round(sum(float(e.get("credits") or 0) for e in entries), 2)
    hints = [f"{len(entries)} entries, net {total} credits in {window}",
             "source_id is the job resourceId (or resourceId_retry) — `clip job list` maps it to a job id"]
    if data.get("complete") is False:
        hints.append("Scan limit reached before the window start — narrow --from/--to")
    render.emit_help(hints)
    return 0


def job_list(cfg, opts, args):
    params = {"jobType": opts.get("type"), "pageNo": opts.get("page") or 1, "pageSize": opts.get("limit") or 20}
    data = api.request(cfg, "GET", "/jobs/page", params=params) or {}
    if opts.get("json"):
        render.emit_json(data)
        return 0
    rows = [{"job_id": j.get("id"), "type": j.get("jobType"), "state": j.get("state"),
             "quoted": j.get("quotedCredits"), "refunded": j.get("creditRefunded"),
             "resource_id": j.get("resourceId"), "created": common.ms_iso(j.get("gmtCreated"))}
            for j in data.get("data") or []]
    if not rows:
        render.emit_empty("jobs", f"page {params['pageNo']}", ["No jobs on this page"])
        return 0
    render.emit_table("jobs", rows, ("job_id", "type", "state", "quoted", "refunded", "resource_id", "created"))
    total = data.get("total")
    hints = [f"{len(rows)} of {total} jobs, newest first", "`clip credit job <job_id>` shows what a job really cost"]
    if total and params["pageNo"] * params["pageSize"] < int(total):
        hints.append(f"More: add `--page {params['pageNo'] + 1}`")
    render.emit_help(hints)
    return 0


def job_key(cfg, opts, args):
    key = args[0].strip()
    data = api.request(cfg, "GET", "/submissions", params={"business": opts.get("business") or "VIDEO", "key": key}) or {}
    if opts.get("json"):
        render.emit_json(data)
        return 0
    render.emit_detail("submission", common.compact({
        "status": data.get("status"),
        "job_id": data.get("jobId"),
        "window_ends": common.ms_iso(data.get("expiresAt")),
    }))
    status = data.get("status")
    if status == "ACCEPTED":
        hint = f"`clip job {data.get('jobId')}` for its state"
    elif status == "UNKNOWN":
        hint = "The charge or enqueue outcome is unknown — check `clip credit ledger` before submitting again"
    elif status == "IN_PROGRESS":
        hint = "Still being submitted — look again in a few seconds"
    else:
        hint = ("Not in the 5-minute window: never accepted, released after a clear failure, or expired — "
                "find it with `clip job list`")
    render.emit_help([hint])
    return 0


COMMANDS = [
    Command(
        path="credit job",
        summary="What one job really cost: quote, debits, refunds and the ledger rows behind them (free)",
        handler=job_credit,
        positional="job_id",
        pos_min=1,
        pos_max=1,
        examples=["clip credit job 315749"],
    ),
    Command(
        path="credit ledger",
        summary=f"Kaloclip credit movements (debits and refunds) in a UTC window of at most {LEDGER_MAX_DAYS} days (free)",
        handler=ledger,
        flags=[
            Flag("--from", "start: YYYY-MM-DD, ISO time or epoch ms", metavar="WHEN"),
            Flag("--to", "end day/time (inclusive day; default: same day as --from)", metavar="WHEN"),
        ],
        examples=["clip credit ledger --from 2026-11-30", "clip credit ledger --from 2026-11-30T09:00:00Z --to 2026-11-30T11:00:00Z"],
    ),
    Command(
        path="job list",
        summary="The account's jobs, newest first, with quoted credits (free)",
        handler=job_list,
        flags=[
            Flag("--type", "job type, e.g. VIDEO_REMAKE, VIDEO_CREATION, REFERENCE_SCRIPT_GENERATE", metavar="TYPE"),
            Flag("--page", "page number", kind="int", default=1, min=1),
            Flag("--limit", "jobs per page (max 100)", kind="int", default=20, min=1, max=100),
        ],
        examples=["clip job list --type VIDEO_REMAKE"],
    ),
    Command(
        path="job key",
        summary="Which job a submit's --idempotency-key produced (only within its 5-minute window; free)",
        handler=job_key,
        flags=[Flag("--business", "VIDEO (videos), SCRIPT (script create), SCRIPT_ANALYSIS", choices=BUSINESSES,
                    default="VIDEO", metavar="BUSINESS")],
        positional="idempotency_key",
        pos_min=1,
        pos_max=1,
        examples=["clip job key 7f3c… --business VIDEO"],
    ),
]
