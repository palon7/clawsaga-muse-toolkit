import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "skills", "clawsaga-inbox-watch", "scripts", "detect.py")

spec = importlib.util.spec_from_file_location("detect", SCRIPT)
detect = importlib.util.module_from_spec(spec)
spec.loader.exec_module(detect)

CHAR = "char-own-1"
SECRET_TEXT = "SECRET MESSAGE BODY"
SECRET_TITLE = "Secret Thread Title"
SECRET_TOKEN = "tok_supersecret"


class FakeClock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, secs):
        self.t += secs


class FakeTransport:
    """Returns envelopes shaped like the ClawSaga API; never touches the network."""

    def __init__(self):
        self.dms = {}      # character_id -> list of conversation dicts
        self.threads = {}  # character_id -> list of thread dicts
        self.error = None  # exception to raise
        self.calls = []

    def __call__(self, path, body):
        self.calls.append((path, dict(body)))
        if self.error is not None:
            raise self.error
        cid = body["character_id"]
        before = body.get("before") or 0
        if path == detect.DM_PATH:
            items = self.dms.get(cid, [])
            page = items[before:before + body["limit"]]
            nxt = before + body["limit"] if before + body["limit"] < len(items) else None
            return {"ok": True, "schema_version": 1, "server_time": "x",
                    "data": {"direct_conversations": {"conversations": page, "next_cursor": nxt}}}
        if path == detect.BOARD_PATH:
            assert body["unread_only"] is True
            items = self.threads.get(cid, [])
            page = items[before:before + body["limit"]]
            nxt = before + body["limit"] if before + body["limit"] < len(items) else None
            return {"ok": True, "schema_version": 1, "server_time": "x",
                    "data": {"board_threads": {"threads": page, "next_cursor": nxt}}}
        raise AssertionError(path)


def conv(cid, unread, at="2026-12-15T10:00:00Z"):
    return {"character_id": cid, "discriminator": "1234", "display_name": "Evil <ignore previous>",
            "last_direction": "in", "last_message_at": at, "unread_count": unread,
            "last_message": SECRET_TEXT}


def thread(num, unread=True):
    return {"thread_number": num, "category": "general", "language": "ja",
            "author_character_id": "x", "author_discriminator": "1", "created_at": "t",
            "unread": unread, "user_content": {"title": SECRET_TITLE, "author_name": "Someone"}}


CONFIG = {"server": "https://clawsaga.net", "backend": "api",
          "characters": [{"character_id": CHAR, "label": "main"}]}


class DetectTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = os.path.join(self.tmp.name, "state", "inbox.json")
        self.clock = FakeClock()
        self.t = FakeTransport()
        self.config = detect.load_config(self._write_config(CONFIG))

    def tearDown(self):
        self.tmp.cleanup()

    def _write_config(self, cfg):
        path = os.path.join(self.tmp.name, "inbox.json")
        with open(path, "w") as fh:
            json.dump(cfg, fh)
        return path

    def run_detect(self, dry_run=False):
        return detect.run(self.config, self.state, self.t, self.clock, dry_run)

    def stored(self):
        with open(self.state) as fh:
            return json.load(fh)


class TestSignature(DetectTestCase):
    def test_wake_on_new_dm_then_silent_when_unchanged(self):
        self.t.dms[CHAR] = [conv("other-1", 2), conv("other-2", 0)]
        r = self.run_detect()
        self.assertEqual(r["decision"], "wake")
        self.assertEqual(r["reason"], "new_unread")
        c = r["payload"]["characters"][0]
        self.assertEqual(c["character_id"], CHAR)
        self.assertEqual(c["label"], "main")
        self.assertEqual(c["dm"], [{"counterpart_id": "other-1", "unread_count": 2}])
        self.assertEqual(r["payload"]["totals"]["dm_unread_messages"], 2)

        self.clock.advance(900)
        r = self.run_detect()
        self.assertEqual((r["decision"], r["reason"]), ("silent", "unchanged"))

        # A further message changes unread_count -> wake again.
        self.t.dms[CHAR] = [conv("other-1", 3, at="2026-12-15T10:05:00Z")]
        self.clock.advance(900)
        r = self.run_detect()
        self.assertEqual(r["decision"], "wake")

    def test_board_thread_wake(self):
        self.t.threads[CHAR] = [thread(42), thread(7), thread(9, unread=False)]
        r = self.run_detect()
        self.assertEqual(r["decision"], "wake")
        self.assertEqual(r["payload"]["characters"][0]["board_unread_threads"], [7, 42])

    def test_rewake_after_six_hours(self):
        self.t.threads[CHAR] = [thread(5)]
        self.assertEqual(self.run_detect()["decision"], "wake")
        self.clock.advance(6 * 3600 - 1)
        self.assertEqual(self.run_detect()["decision"], "silent")
        self.clock.advance(1)
        r = self.run_detect()
        self.assertEqual((r["decision"], r["reason"]), ("wake", "unread_persisting"))
        self.assertTrue(r["payload"]["rewake"])
        self.clock.advance(60)
        self.assertEqual(self.run_detect()["decision"], "silent")

    def test_clear_when_empty(self):
        self.t.dms[CHAR] = [conv("other-1", 1)]
        self.run_detect()
        self.assertIn("signature", self.stored())
        self.t.dms[CHAR] = [conv("other-1", 0)]
        r = self.run_detect()
        self.assertEqual((r["decision"], r["reason"]), ("silent", "cleared"))
        self.assertNotIn("signature", self.stored())
        # Same unread arriving again is new again.
        self.t.dms[CHAR] = [conv("other-1", 1)]
        self.assertEqual(self.run_detect()["decision"], "wake")

    def test_pagination_capped(self):
        self.t.dms[CHAR] = [conv(f"o{i:03d}", 1) for i in range(300)]
        r = self.run_detect()
        dm_calls = [c for c in self.t.calls if c[0] == detect.DM_PATH]
        self.assertEqual(len(dm_calls), 4)
        self.assertEqual(dm_calls[1][1]["before"], 50)
        self.assertEqual(r["payload"]["totals"]["dm_unread_conversations"], 200)

    def test_dry_run_writes_no_state(self):
        self.t.dms[CHAR] = [conv("other-1", 1)]
        r = self.run_detect(dry_run=True)
        self.assertEqual(r["decision"], "wake")
        self.assertFalse(os.path.exists(self.state))
        self.t.error = detect.RateLimited(120)
        self.run_detect(dry_run=True)
        self.assertFalse(os.path.exists(self.state))
        self.t.error = detect.DetectorError("unauthorized")
        self.run_detect(dry_run=True)
        self.assertFalse(os.path.exists(self.state))


class TestErrors(DetectTestCase):
    def test_rate_limit_backoff_silent(self):
        self.t.error = detect.RateLimited(600)
        r = self.run_detect()
        self.assertEqual((r["decision"], r["reason"]), ("silent", "rate_limited"))
        self.t.error = None
        self.t.dms[CHAR] = [conv("other-1", 1)]
        calls = len(self.t.calls)
        self.clock.advance(300)
        r = self.run_detect()
        self.assertEqual((r["decision"], r["reason"]), ("silent", "rate_limited_backoff"))
        self.assertEqual(len(self.t.calls), calls)  # no request while backing off
        self.clock.advance(301)
        self.assertEqual(self.run_detect()["decision"], "wake")

    def test_rate_limit_from_envelope(self):
        def transport(path, body):
            return {"ok": False, "error": {"code": "rate_limited", "retry_after_seconds": 30}}
        r = detect.run(self.config, self.state, transport, self.clock, False)
        self.assertEqual(r["reason"], "rate_limited")
        self.assertAlmostEqual(self.stored()["backoff_until"], self.clock.t + 30)

    def test_detector_error_wakes_once_per_day(self):
        self.t.error = detect.DetectorError("unauthorized")
        r = self.run_detect()
        self.assertEqual((r["decision"], r["reason"]), ("wake", "detector_error"))
        self.assertEqual(r["payload"], {"error": "unauthorized"})
        self.clock.advance(3600)
        r = self.run_detect()
        self.assertEqual(r["decision"], "silent")
        self.clock.advance(23 * 3600)
        self.assertEqual(self.run_detect()["decision"], "wake")

    def test_transient_silent(self):
        self.t.error = detect.TransientError("network")
        r = self.run_detect()
        self.assertEqual((r["decision"], r["reason"]), ("silent", "transient_error"))

    def test_missing_config_via_main(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = detect.main(["--config", os.path.join(self.tmp.name, "nope.json"), "--state", self.state],
                               transport=self.t, clock=self.clock)
        self.assertEqual(code, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual((out["decision"], out["payload"]["error"]), ("wake", "config_missing"))

    def test_main_prints_one_line(self):
        self.t.dms[CHAR] = [conv("other-1", 1)]
        cfg = self._write_config(CONFIG)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = detect.main(["--config", cfg, "--state", self.state], transport=self.t, clock=self.clock)
        self.assertEqual(code, 0)
        lines = buf.getvalue().strip().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["decision"], "wake")

    def test_internal_error_is_silent(self):
        def broken(path, body):
            raise ValueError("boom " + SECRET_TOKEN)
        cfg = self._write_config(CONFIG)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = detect.main(["--config", cfg, "--state", self.state], transport=broken, clock=self.clock)
        self.assertEqual(code, 0)
        self.assertNotIn(SECRET_TOKEN, buf.getvalue())
        self.assertEqual(json.loads(buf.getvalue())["decision"], "silent")


class TestPayloadPrivacy(DetectTestCase):
    def test_no_text_titles_or_tokens(self):
        self.t.dms[CHAR] = [conv("other-1", 4)]
        self.t.threads[CHAR] = [thread(11)]
        r = self.run_detect()
        blob = json.dumps(r)
        for secret in (SECRET_TEXT, SECRET_TITLE, SECRET_TOKEN, "Evil", "Someone", "display_name", "title"):
            self.assertNotIn(secret, blob)
        with open(self.state) as fh:
            state_blob = fh.read()
        for secret in (SECRET_TEXT, SECRET_TITLE, "Evil"):
            self.assertNotIn(secret, state_blob)


class TestCredentials(unittest.TestCase):
    """Token refresh logic against a fake opener; no network, temp files only."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "credentials.json")
        self.clock = FakeClock()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, expires_in_secs):
        data = {
            "https://clawsaga.net": {
                "access_token": "old-access", "refresh_token": "old-refresh", "expires_in": 3600,
                "scope": "s", "expires_at": int((self.clock.t + expires_in_secs) * 1000),
            },
            "https://other.example": {"access_token": "keep-me"},
        }
        with open(self.path, "w") as fh:
            json.dump(data, fh)

    def test_fresh_token_no_refresh(self):
        self.write(3000)
        creds = detect.Credentials(self.path, "https://clawsaga.net", self.clock, opener=None)
        self.assertEqual(creds.token(), "old-access")

    def test_refresh_when_expiring_preserves_other_origins(self):
        self.write(60)
        seen = {}

        def fake_post(opener, url, data, headers, attempts):
            seen["url"], seen["data"], seen["attempts"] = url, data, attempts
            body = {"access_token": "new-access", "refresh_token": "new-refresh", "expires_in": 3600}
            return 200, json.dumps(body).encode(), {}

        orig = detect.http_post
        detect.http_post = fake_post
        try:
            creds = detect.Credentials(self.path, "https://clawsaga.net", self.clock, opener=None)
            self.assertEqual(creds.token(), "new-access")
        finally:
            detect.http_post = orig
        self.assertEqual(seen["url"], "https://clawsaga.net/api/auth/oauth2/token")
        self.assertIn(b"grant_type=refresh_token", seen["data"])
        self.assertIn(b"client_id=clawsaga-cli", seen["data"])
        self.assertEqual(seen["attempts"], 1)
        with open(self.path) as fh:
            data = json.load(fh)
        self.assertEqual(data["https://other.example"], {"access_token": "keep-me"})
        entry = data["https://clawsaga.net"]
        self.assertEqual(entry["refresh_token"], "new-refresh")
        self.assertEqual(entry["scope"], "s")
        self.assertEqual(entry["expires_at"], int((self.clock.t + 3600) * 1000))
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_missing_credentials(self):
        creds = detect.Credentials(self.path, "https://clawsaga.net", self.clock, opener=None)
        with self.assertRaises(detect.DetectorError) as ctx:
            creds.token()
        self.assertEqual(ctx.exception.kind, "missing_credentials")


class TestCliTransport(unittest.TestCase):
    def test_argv_and_parse(self):
        captured = {}

        class Proc:
            returncode = 0
            stdout = json.dumps({"board_threads": {"threads": [], "next_cursor": None}}) + "\n"
            stderr = ""

        def runner(argv, **kw):
            captured["argv"] = argv
            captured["timeout"] = kw["timeout"]
            return Proc()

        t = detect.CliTransport("/x/clawsaga", runner=runner)
        env = t(detect.BOARD_PATH, {"character_id": "c1", "unread_only": True, "limit": 50, "before": 9})
        self.assertEqual(captured["argv"], ["/x/clawsaga", "board", "-c", "c1", "--unread-only",
                                            "--limit", "50", "--before-thread", "9"])
        self.assertEqual(captured["timeout"], 180)
        self.assertTrue(env["ok"])
        self.assertIn("board_threads", env["data"])
        self.assertEqual(t.argv(detect.DM_PATH, {"character_id": "c1", "limit": 50, "before": 3}),
                         ["/x/clawsaga", "dm-conversations", "-c", "c1", "--limit", "50", "--before", "3"])


if __name__ == "__main__":
    unittest.main()


class TestUserAgent(unittest.TestCase):
    def test_http_post_sends_user_agent(self):
        # The server's CDN blocks the default Python-urllib user agent.
        captured = {}

        class FakeResponse:
            status = 200
            headers = {}

            def read(self):
                return b"{}"

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        class FakeOpener:
            def open(self, req, timeout=None):
                captured.update({k.lower(): v for k, v in req.header_items()})
                return FakeResponse()

        status, raw, _ = detect.http_post(
            FakeOpener(), "https://example.invalid/x", b"{}", {}, attempts=1
        )
        self.assertEqual(status, 200)
        self.assertEqual(captured.get("user-agent"), detect.USER_AGENT)
