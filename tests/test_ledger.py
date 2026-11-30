"""Read-only reconciliation commands and environment hints."""

import pytest

from kaloclip import config
from kaloclip.cli import main


def run(capsys, *argv):
    code = main(list(argv))
    return code, capsys.readouterr().out


def ok(data):
    return {"success": True, "code": None, "message": None, "data": data}


A4_JOB = {"jobId": 315749, "jobType": "VIDEO_REMAKE", "resourceId": "vr_20261130174217151_422573",
          "state": "completed", "quotedCredits": 8, "debitedCredits": 8, "refundedCredits": 0, "netCredits": 8,
          "retryCount": 0, "complete": True,
          "entries": [{"id": 1, "changeType": "SUB", "credits": -8, "sourceId": "vr_20261130174217151_422573_0",
                       "gmtCreated": 1796031737194}]}


def test_credit_job_shows_quote_debit_refund_and_source_rows(capsys, env):
    env.responses["/jobs/credit"] = ok(A4_JOB)
    code, out = run(capsys, "credit", "job", "315749")
    assert code == 0
    assert env.requests[-1][1:3] == ("/jobs/credit", {"jobId": "315749"})
    for needle in ("quoted: 8", "debited: 8", "net: 8", "vr_20261130174217151_422573_0"):
        assert needle in out


def test_credit_job_flags_net_that_differs_from_quote(capsys, env):
    env.responses["/jobs/credit"] = ok(A4_JOB | {"debitedCredits": 16, "refundedCredits": 0, "netCredits": 16})
    _, out = run(capsys, "credit", "job", "315749")
    assert "differs from the quote" in out


def test_bare_credit_and_job_still_work(capsys, env):
    env.responses["/credits"] = ok({"totalRemain": 1502})
    env.responses["/jobs"] = ok({"id": 9, "state": "completed"})
    assert run(capsys, "credit")[0] == 0
    assert run(capsys, "job", "9")[0] == 0
    assert [r[1] for r in env.requests] == ["/credits", "/jobs"]


def test_ledger_sends_utc_day_window(capsys, env):
    env.responses["/credits/ledger"] = ok({"complete": True, "entries": [
        {"gmtCreated": 1796031737194, "changeType": "SUB", "credits": -8, "sourceId": "vr_a_0"},
        {"gmtCreated": 1796031737754, "changeType": "RET", "credits": 8, "sourceId": "vr_a_0"}]})
    code, out = run(capsys, "credit", "ledger", "--from", "2026-11-30")
    assert code == 0
    query = env.requests[-1][2]
    assert (int(query["from"]), int(query["to"])) == (1795996800000, 1796083200000)
    assert "net 0.0 credits" in out


@pytest.mark.parametrize("argv,needle", [
    (["credit", "ledger"], "--from is required"),
    (["credit", "ledger", "--from", "2026-10-01", "--to", "2026-11-30"], "at most 31 days"),
    (["credit", "ledger", "--from", "nope"], "not a date/time"),
])
def test_ledger_usage_errors_send_nothing(capsys, env, argv, needle):
    code, out = run(capsys, *argv)
    assert code == 2 and needle in out
    assert env.requests == []


def test_job_list_and_key_lookup(capsys, env):
    env.responses["/jobs/page"] = ok({"total": 1, "data": [{"id": 315749, "jobType": "VIDEO_REMAKE",
                                                           "state": "completed", "quotedCredits": 8}]})
    env.responses["/submissions"] = ok({"status": "ACCEPTED", "jobId": 315749, "expiresAt": 1796032037194})
    code, out = run(capsys, "job", "list", "--type", "VIDEO_REMAKE")
    assert code == 0 and "315749" in out
    assert env.requests[-1][2] == {"jobType": "VIDEO_REMAKE", "pageNo": "1", "pageSize": "20"}
    code, out = run(capsys, "job", "key", "k-1", "--business", "VIDEO")
    assert code == 0 and "ACCEPTED" in out and "clip job 315749" in out
    assert env.requests[-1][2] == {"business": "VIDEO", "key": "k-1"}


def test_unknown_key_lookup_points_to_ledger_and_list(capsys, env):
    env.responses["/submissions"] = ok({"status": "UNKNOWN"})
    _, out = run(capsys, "job", "key", "k-2")
    assert "clip credit ledger" in out


def test_config_names_the_environment(capsys, env, monkeypatch):
    monkeypatch.setenv("KALOCLIP_BASE_URL", config.STAGING_BASE_URL)
    _, out = run(capsys, "config")
    assert "staging (from env KALOCLIP_BASE_URL)" in out
    monkeypatch.setenv("KALOCLIP_BASE_URL", config.DEFAULT_BASE_URL)
    _, out = run(capsys, "config")
    assert "production (from env KALOCLIP_BASE_URL)" in out


def test_not_found_names_environment_and_masked_key(capsys, env):
    env.responses["/jobs"] = ok(None) | {"success": False, "code": "RESOURCE_NOT_FOUND", "message": "ai job not found: 1"}
    code, out = run(capsys, "job", "1")
    assert code == 1
    assert "Looked up on custom (http://127.0.0.1:" in out
    assert "…-key" in out and "test-key" not in out
