import datetime
import json

from kaloclip.cli import main


def ok(data):
    return {"success": True, "code": None, "message": None, "data": data}


def fail(code, message, data=None):
    return {"success": False, "code": code, "message": message, "data": data}


def run(capsys, *argv):
    code = main(list(argv))
    return code, capsys.readouterr().out


def calls(server, method, path):
    return [r for r in server.requests if r[0] == method and r[1] == path]


PUBLISH = ["instagram", "publish", "--account", "1001", "--asset", "2001", "--caption", "New reel"]


def test_instagram_accounts_use_id_as_link_id(capsys, env):
    env.responses["/instagram-publish/accounts"] = ok([
        {"id": 1001, "accountName": "kaloclip_us", "accountUserType": "BUSINESS", "expired": False},
        {"id": 1002, "accountName": "personal", "accountUserType": "PERSONAL", "expired": False},
    ])
    code, out = run(capsys, "instagram", "accounts")
    assert code == 0, out
    assert "1001,kaloclip_us,BUSINESS,false,true" in out
    assert "1002,personal,PERSONAL,false,false" in out


def test_instagram_auth_prints_url(capsys, env):
    env.responses["/instagram-publish/auth-url"] = ok({"authUrl": "https://fb/auth?state=ig"})
    code, out = run(capsys, "instagram", "auth")
    assert code == 0 and "https://fb/auth?state=ig" in out
    assert calls(env, "POST", "/instagram-publish/auth-url")


def test_instagram_publish_dry_run_and_wait(capsys, env):
    code, out = run(capsys, *PUBLISH)
    assert code == 0 and "Nothing was sent" in out and "--yes" in out
    assert env.requests == []

    env.responses["/instagram-publish/videos"] = ok({"id": 3001, "status": "INIT"})
    env.responses["/instagram-publish/videos/result"] = [
        ok({"id": 3001, "status": "PUBLISHING"}),
        ok({"id": 3001, "status": "SUCCESS", "permalink": "https://www.instagram.com/reel/abc/",
            "videoId": "1789", "publishMode": "NOW"}),
    ]
    code, out = run(capsys, *PUBLISH, "--yes", "--wait")
    assert code == 0, out
    assert "https://www.instagram.com/reel/abc/" in out
    (_, _, _, _, body), = calls(env, "POST", "/instagram-publish/videos")
    assert body == {
        "linkId": 1001, "assetId": 2001, "publishMode": "NOW",
        "isAiGenerated": True, "caption": "New reel",
    }
    assert calls(env, "GET", "/instagram-publish/videos/result")[0][2] == {"id": "3001"}


def test_instagram_publish_rejects_long_caption(capsys, env):
    code, out = run(capsys, "instagram", "publish", "--account", "1001", "--asset", "2001",
                    "--caption", "x" * 2201)
    assert code == 2 and "2200" in out and env.requests == []
    code, out = run(capsys, "instagram", "publish", "--account", "1001", "--asset", "2001",
                    "--caption", " ".join(f"#t{i}" for i in range(31)))
    assert code == 2 and "hashtags" in out and env.requests == []
    code, out = run(capsys, "instagram", "publish", "--account", "1001", "--asset", "2001",
                    "--caption", " ".join(f"@u{i}" for i in range(21)))
    assert code == 2 and "mentions" in out and env.requests == []


def test_instagram_duplicate_does_not_resubmit(capsys, env):
    env.responses["/instagram-publish/videos"] = (409, fail("PUBLISH_DUPLICATE", "dup"))
    code, out = run(capsys, *PUBLISH, "--yes")
    assert code == 1 and "records --asset" in out
    assert len(calls(env, "POST", "/instagram-publish/videos")) == 1


def test_instagram_records_and_cancel(capsys, env):
    env.responses["/instagram-publish/videos/page"] = ok({
        "data": [{"id": 3001, "status": "SUCCESS", "assetId": 2001,
                  "permalink": "https://www.instagram.com/reel/abc/"}],
        "pageNo": 1, "pageSize": 20, "total": 1,
    })
    code, out = run(capsys, "instagram", "records", "--asset", "2001")
    assert code == 0 and "3001" in out
    assert calls(env, "GET", "/instagram-publish/videos/page")[0][2]["assetId"] == "2001"

    env.responses["/instagram-publish/videos/result"] = ok({"id": 3001, "status": "CANCEL"})
    code, out = run(capsys, "instagram", "cancel", "3001")
    assert code == 0 and "Cancelled" in out
    assert calls(env, "POST", "/instagram-publish/videos/cancel")[0][4] == {"id": 3001}


def test_facebook_accounts_and_publish_body(capsys, env):
    env.responses["/facebook-publish/accounts"] = ok([
        {"id": 1001, "accountName": "Kaloclip Official", "accountUserType": "PAGE", "expired": False},
    ])
    code, out = run(capsys, "facebook", "accounts")
    assert code == 0 and "1001,Kaloclip Official,PAGE,false,true" in out

    env.responses["/facebook-publish/videos"] = ok({"id": 3001, "status": "INIT"})
    code, out = run(capsys, "facebook", "publish", "--account", "1001", "--asset", "2001", "--yes")
    assert code == 0, out
    (_, _, _, _, body), = calls(env, "POST", "/facebook-publish/videos")
    assert body == {"linkId": 1001, "assetId": 2001, "publishMode": "NOW", "isAiGenerated": True}


def test_instagram_schedule_wait_stops_at_pending_publish(capsys, env):
    when = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=2)).isoformat()
    env.responses["/instagram-publish/videos"] = ok({"id": 3001, "status": "PENDING_PUBLISH"})
    env.responses["/instagram-publish/videos/result"] = ok({
        "id": 3001, "status": "PENDING_PUBLISH", "publishMode": "SCHEDULE",
    })
    code, out = run(capsys, "instagram", "publish", "--account", "1001", "--asset", "2001",
                    "--schedule", when, "--yes", "--wait")
    assert code == 0 and "PENDING_PUBLISH" in out and "clip instagram cancel 3001" in out
    assert len(calls(env, "GET", "/instagram-publish/videos/result")) == 1


def test_facebook_schedule_dry_run_warns_about_long_cancel(capsys, env):
    code, out = run(capsys, "facebook", "publish", "--account", "1001", "--asset", "2001",
                    "--schedule", "2099-01-01T00:00:00+00:00")
    # far-future schedule is rejected locally (>30 days) — use a near schedule instead
    assert code == 2 and env.requests == []

    soon = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=5)).isoformat()
    code, out = run(capsys, "facebook", "publish", "--account", "1001", "--asset", "2001",
                    "--schedule", soon)
    assert code == 0 and "cannot be cancelled" not in out and env.requests == []

    later = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=2)).isoformat()
    code, out = run(capsys, "facebook", "publish", "--account", "1001", "--asset", "2001",
                    "--schedule", later)
    assert code == 0 and "cannot be cancelled" in out and env.requests == []


def test_publish_rejects_empty_schedule(capsys, env):
    for platform in ("instagram", "facebook"):
        code, out = run(capsys, platform, "publish", "--account", "1001", "--asset", "2001",
                        "--schedule", "", "--yes")
        assert code == 2 and "must not be empty" in out
        code, out = run(capsys, platform, "publish", "--account", "1001", "--asset", "2001",
                        "--schedule", "   ", "--yes")
        assert code == 2 and "must not be empty" in out
    assert env.requests == []


def test_instagram_wait_keeps_record_id_when_polling_fails(capsys, env):
    env.responses["/instagram-publish/videos"] = ok({"id": 3001, "status": "INIT"})
    env.responses["/instagram-publish/videos/result"] = (503, None)
    code, out = run(capsys, *PUBLISH, "--yes", "--wait")
    assert code == 1
    assert "3001" in out and "clip instagram status 3001 --wait" in out
    assert "don't publish the asset again" in out
    assert len(calls(env, "POST", "/instagram-publish/videos")) == 1


def test_facebook_json_dry_run_includes_long_schedule_warning(capsys, env):
    later = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=2)).isoformat()
    code, out = run(capsys, "facebook", "publish", "--account", "1001", "--asset", "2001",
                    "--schedule", later, "--json")
    assert code == 0 and env.requests == []
    preview = json.loads(out)["dry_run"]
    assert preview["body"]["publishMode"] == "SCHEDULE"
    assert "cannot be cancelled" in preview["warning"]


def test_facebook_scheduled_success_is_not_reported_as_posted(capsys, env):
    future = int((datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=2)).timestamp() * 1000)
    env.responses["/facebook-publish/videos/result"] = ok({
        "id": 3001, "status": "SUCCESS", "publishMode": "SCHEDULE", "publishTime": future,
        "permalink": "https://www.facebook.com/reel/abc/",
    })
    code, out = run(capsys, "facebook", "status", "3001")
    assert code == 0 and "Scheduled for" in out and "Posted" not in out


def test_facebook_cancel_error_mentions_long_schedule(capsys, env):
    env.responses["/facebook-publish/videos/cancel"] = fail(
        "PUBLISH_CANCEL_NOT_ALLOWED", "Only PENDING_PUBLISH records can be cancelled")
    code, out = run(capsys, "facebook", "cancel", "3001")
    assert code == 1 and "more than 10 minutes" in out
