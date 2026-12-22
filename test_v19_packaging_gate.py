"""v1.9 tests: packaging gate, widened-gate auto-approve, LinkedIn
native video, per-asset metrics, Bluesky host. Mock-only, no network."""
import asyncio
import json
import os
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

_TEMP = tempfile.TemporaryDirectory()
os.environ.setdefault("TAPAS_DATA_DIR", _TEMP.name)
os.environ.setdefault("TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ.setdefault("GEMINI_API_KEY", "")
import server
from services import asset_metrics, packaging_gate

TOPIC = ("ai agent governance gap, guardian agents, "
         "unauthorized ai agent transactions, internal policy violations, "
         "enterprise ai governance readiness")
GOOD_TITLE = "Guardian Agents: AI Agent Governance Gap Hits 80%"


class PackagingGateTests(unittest.TestCase):
    def test_strong_packaging_scores_high(self):
        payload = {"topic": TOPIC, "media": {
            "title": GOOD_TITLE,
            "tags": TOPIC.split(", ") + ["change readiness", "change management",
                    "organisational change", "transformation leadership",
                    "changereadyx", "ram narayanan", "tapas advisory",
                    "go-live readiness"],
            "thumbnail_path": "/tmp/thumb.jpg"}}
        r = packaging_gate.score_packaging(payload, "", "youtube")
        self.assertGreaterEqual(r["score"], 90, r)
        self.assertFalse(r["packaging_hold"])

    def test_weak_packaging_held_with_reasons(self):
        r = packaging_gate.score_packaging(
            {"topic": TOPIC, "media": {"title": "AI Agents Scale Fast. Governance Doesn't."}},
            "", "youtube")
        self.assertTrue(r["packaging_hold"])
        self.assertIn("title contains no exact topic phrase", r["reasons"])
        self.assertIn("no thumbnail set", r["reasons"])

    def test_missing_inputs_never_invented(self):
        r = packaging_gate.score_packaging({}, "", "linkedin")
        self.assertEqual(r["components"]["stat_hook"]["points"], 0.0)
        self.assertNotIn("topic_phrase", r["components"])  # excluded, not faked


class AssetMetricsTests(unittest.TestCase):
    def test_extract_and_csv(self):
        rows = asset_metrics.extract_assets("bluesky", {
            "handle": "tapasadvisory.bsky.social", "provenance": "test",
            "posts": [{"uri": "at://did/app.bsky.feed.post/abc", "text": "hi",
                       "likes": 3, "replies": 1, "reposts": 2}]})
        self.assertEqual(rows[0]["register_key"],
                         "bluesky:at://did/app.bsky.feed.post/abc")
        self.assertEqual(rows[0]["engagement"], 6)
        self.assertIsNone(rows[0]["business_enquiries"])  # never fabricated
        self.assertIn("register_key", asset_metrics.to_csv(rows).splitlines()[0])

    def test_bluesky_host_is_api_bsky_app(self):
        src = Path(server.__file__).read_text()
        self.assertIn("https://api.bsky.app/xrpc/app.bsky.feed.searchPosts", src)
        self.assertNotIn("public.api.bsky.app", src)


class WidenedGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(os.environ, {
            "TAPAS_GROWTH_DRAFTS_ENABLED": "true",
            "TAPAS_GROWTH_SINCE": server.iso(server.utc_now() - timedelta(days=1)),
            "TAPAS_YOUTUBE_CHANNEL_ID": "channel",
            "TAPAS_LINKEDIN_MEMBER_ID": "member",
            "TAPAS_INSTAGRAM_ACCOUNT_ID": "111",
            "TAPAS_SUBSTACK_HOST": "ramchangereadyx.substack.com",
            "TAPAS_X_ACCOUNT_ID": "123",
            "TAPAS_X_ZERO_COST_CONFIRMED": "false",
            "TAPAS_WIDENED_GATE_AUTO_APPROVE": "true",
            "TAPAS_MEDIA_ROOT": self.tmp.name})
        self.env.start(); self.addCleanup(self.env.stop)
        dbpatch = patch.object(server, "DB_PATH", Path(self.tmp.name) / "t.sqlite3")
        dbpatch.start(); self.addCleanup(dbpatch.stop)
        server.init_db()
        self.client = TestClient(server.app)
        self.addCleanup(self.client.close)
        with server.db() as c:
            for provider, owner, scopes in [
                    ("linkedin", "member", "w_member_social"),
                    ("instagram", "111", "instagram_business_content_publish"),
                    ("youtube", "channel", "https://www.googleapis.com/auth/youtube.readonly"),
                    ("x", "123", "tweet.write")]:
                c.execute("INSERT INTO connections(provider,status,account_id,scopes) "
                          "VALUES(?,'connected',?,?)", (provider, owner, scopes))
        self.pub = {"platform": "youtube", "external_id": "abcdefghijk",
                    "verified_owner": "channel",
                    "url": "https://www.youtube.com/watch?v=abcdefghijk",
                    "title": GOOD_TITLE, "topic": TOPIC,
                    "text": GOOD_TITLE + "\nBody with diagnostic link.",
                    "published_at": server.iso(server.utc_now() - timedelta(minutes=1))}

    def _mark_source_executed(self):
        with server.db() as c:
            c.execute(
                "INSERT INTO approval_queue(action_type,platform,title,payload_json,"
                "proposed_by,status,created_at,expires_at,approved_by,approved_at) "
                "VALUES('publish_post','youtube','flagship',?,'ram','executed',?,?,?,?)",
                (json.dumps({"execution": {"post_id": "abcdefghijk",
                                           "url": self.pub["url"]}}),
                 server.iso(), server._approval_expires_at(), "ram", server.iso()))

    def queue(self):
        return self.client.get("/api/approvals/queue").json()["approvals"]

    def test_unapproved_source_stays_pending(self):
        server._queue_growth(self.pub)
        linkedin = [r for r in self.queue() if r["platform"] == "linkedin"
                    and r["action_type"] == "publish_post"]
        self.assertTrue(linkedin)
        self.assertTrue(all(r["status"] == "pending_approval" for r in linkedin))

    def test_approved_flagship_leg_auto_approves(self):
        self._mark_source_executed()
        server._queue_growth(self.pub)
        linkedin = [r for r in self.queue() if r["platform"] == "linkedin"
                    and r["action_type"] == "publish_post"]
        self.assertEqual(len(linkedin), 1)
        self.assertEqual(linkedin[0]["status"], "approved")
        self.assertEqual(linkedin[0]["approved_by"], "system/widened-gate")
        self.assertIn("youtube:abcdefghijk", linkedin[0]["decision_notes"])
        self.assertIsNotNone(linkedin[0]["packaging"]["score"])

    def test_below_bar_leg_held_for_ram(self):
        self._mark_source_executed()
        weak = dict(self.pub, title="Short", text="Short\nBody.")
        server._queue_growth(weak)
        linkedin = [r for r in self.queue() if r["platform"] == "linkedin"
                    and r["action_type"] == "publish_post"]
        self.assertEqual(linkedin[0]["status"], "pending_approval")
        self.assertEqual(linkedin[0]["packaging_hold"], 1)

    def test_native_video_leg_seeded_as_review(self):
        server._queue_growth(self.pub)
        native = [r for r in self.queue()
                  if (r["payload"].get("growth") or {}).get("leg") == "linkedin_native_video"]
        self.assertEqual(len(native), 1)
        self.assertEqual(native[0]["action_type"], "distribution_review")

    def test_metrics_endpoints_and_enquiry(self):
        with server.db() as c:
            n = server._record_asset_metrics(c, "youtube", {
                "provenance": "test",
                "assets": [{"external_id": "abcdefghijk", "views": "123",
                            "likes": 4, "comments": 2,
                            "url": self.pub["url"], "title": GOOD_TITLE}]})
        self.assertEqual(n, 1)
        assets = self.client.get("/api/analytics/assets").json()["assets"]
        self.assertEqual(assets[0]["views"], 123)
        self.assertIsNone(assets[0]["business_enquiries"])
        csv_text = self.client.get("/api/analytics/assets.csv").text
        self.assertIn("youtube:abcdefghijk", csv_text)
        r = self.client.post(
            "/api/analytics/assets/youtube:abcdefghijk/enquiries",
            json={"business_enquiries": 2, "enquiry_source": "CRM manual"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["business_enquiries"], 2)
        missing = self.client.post(
            "/api/analytics/assets/youtube:nope/enquiries",
            json={"business_enquiries": 1, "enquiry_source": "CRM manual"})
        self.assertEqual(missing.status_code, 404)


class LinkedInNativeVideoPublishTests(unittest.TestCase):
    def test_upload_flow_and_blocked_reason(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        video = Path(tmp.name) / "short.mp4"; video.write_bytes(b"\x00" * 2048)
        env = patch.dict(os.environ, {"TAPAS_MEDIA_ROOT": tmp.name})
        env.start(); self.addCleanup(env.stop)

        class Resp:
            def __init__(self, status=200, json_data=None, headers=None):
                self.status_code = status; self._json = json_data or {}
                self.headers = headers or {}
            def json(self): return self._json

        class Client:
            def __init__(self, fail_init=False): self.fail_init = fail_init; self.calls = []
            async def post(self, url, headers=None, json=None):
                self.calls.append(url)
                if "initializeUpload" in url:
                    if self.fail_init: return Resp(403)
                    return Resp(200, {"value": {"video": "urn:li:video:1",
                        "uploadToken": "tok",
                        "uploadInstructions": [{"uploadUrl": "https://up.example/1",
                                                "firstByte": 0, "lastByte": 2047}]}})
                return Resp(200)
            async def put(self, url, content=None, headers=None):
                return Resp(201, headers={"etag": '"etag1"'})

        urn = asyncio.run(server._linkedin_upload_video(
            Client(), {"Authorization": "Bearer x"}, "member", str(video)))
        self.assertEqual(urn, "urn:li:video:1")
        with self.assertRaises(Exception) as ctx:
            asyncio.run(server._linkedin_upload_video(
                Client(fail_init=True), {"Authorization": "Bearer x"},
                "member", str(video)))
        self.assertIn("blocked", str(ctx.exception.detail))


if __name__ == "__main__":
    unittest.main()
