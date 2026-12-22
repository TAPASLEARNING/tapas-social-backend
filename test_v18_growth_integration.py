"""Mock-only v1.8.0 growth queue integration tests; no live network."""
import asyncio
import os
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

_TEMP=tempfile.TemporaryDirectory()
os.environ["TAPAS_DATA_DIR"]=_TEMP.name
os.environ["TOKEN_ENCRYPTION_KEY"]=Fernet.generate_key().decode()
os.environ["GEMINI_API_KEY"]=""
import server

class GrowthIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env=patch.dict(os.environ,{"TAPAS_GROWTH_DRAFTS_ENABLED":"true","TAPAS_GROWTH_SINCE":server.iso(server.utc_now()-timedelta(days=1)),"TAPAS_YOUTUBE_CHANNEL_ID":"channel","TAPAS_LINKEDIN_MEMBER_ID":"member","TAPAS_INSTAGRAM_ACCOUNT_ID":"111","TAPAS_SUBSTACK_HOST":"ramchangereadyx.substack.com","TAPAS_X_ACCOUNT_ID":"123","TAPAS_X_ZERO_COST_CONFIRMED":"false","AUTO_PUBLISH_ENABLED":"true","AUTO_PUBLISH_DRY_RUN":"false","PUBLICATION_EVENTS_ENABLED":"false","ENGAGEMENT_INTELLIGENCE_ENABLED":"false","TAPAS_MEDIA_HOSTS":"assets.example.org","TAPAS_MEDIA_ROOT":self.tmp.name})
        self.env.start()
        self.addCleanup(self.env.stop)
        dbpatch=patch.object(server,"DB_PATH",Path(self.tmp.name)/"test.sqlite3")
        dbpatch.start()
        self.addCleanup(dbpatch.stop)
        server.init_db()
        self.client=TestClient(server.app)
        self.addCleanup(self.client.close)
        with server.db() as c:
            for provider,owner,scopes in [("linkedin","member","w_member_social"),("instagram","111","instagram_business_content_publish"),("youtube","channel","https://www.googleapis.com/auth/youtube.readonly"),("x","123","tweet.write")]:
                c.execute("INSERT INTO connections(provider,status,account_id,scopes) VALUES(?,'connected',?,?)",(provider,owner,scopes))
        self.pub={"platform":"youtube","external_id":"abcdefghijk","verified_owner":"channel","url":"https://www.youtube.com/watch?v=abcdefghijk","title":"ERP readiness","text":"Source content","published_at":server.iso(server.utc_now()-timedelta(minutes=1))}
    def queue(self):
        return self.client.get("/api/approvals/queue").json()["approvals"]
    def cycle(self):
        return asyncio.run(server.run_auto_publish_cycle())
    def test_pending_then_approved_once(self):
        ids=server._queue_growth(self.pub)
        self.assertEqual(len(ids),5)  # v1.9: + LinkedIn native-video leg
        self.assertEqual(server._queue_growth(self.pub),[])
        row=next(x for x in self.queue() if x["platform"]=="linkedin" and x["action_type"]=="publish_post")  # v1.9 native-video review leg also exists
        calls=[]
        async def mock(provider,text,payload=None):
            calls.append((provider,text))
            return {"post_id":"urn:li:share:123","url":"https://www.linkedin.com/feed/update/urn:li:share:123/"}
        with patch.object(server,"_publish_via_provider",mock):
            self.cycle(); self.assertEqual(calls,[])
            response=self.client.post(f"/api/approvals/{row['id']}/action",json={"decision":"approve","actor":"owner"})
            self.assertEqual(response.status_code,200,response.text)
            self.cycle(); self.cycle()
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0][0],"linkedin")
        self.assertIn(self.pub["url"],calls[0][1])
    def test_instagram_prepare_does_not_approve(self):
        server._queue_growth(self.pub)
        row=next(x for x in self.queue() if x["platform"]=="instagram")
        url=f"/api/growth/drafts/{row['id']}/prepare"
        bad=self.client.post(url,json={"text":"caption","media":{"image_url":"https://evil.example/a.jpg"}})
        self.assertEqual(bad.status_code,422)
        ok=self.client.post(url,json={"text":"caption","media":{"image_url":"https://assets.example.org/a.jpg"}})
        self.assertEqual(ok.status_code,200,ok.text)
        prepared=next(x for x in self.queue() if x["id"]==ok.json()["approval_id"])
        self.assertEqual(prepared["status"],"pending_approval")
        self.assertEqual(self.client.post(url,json={"text":"caption","media":{"image_url":"https://assets.example.org/a.jpg"}}).status_code,409)
    def test_x_and_substack_manual(self):
        server._queue_growth(self.pub)
        for p in ("x","substack"):
            row=next(x for x in self.queue() if x["platform"]==p)
            self.assertEqual(row["action_type"],"distribution_review")
            self.assertEqual(self.client.post(f"/api/growth/drafts/{row['id']}/prepare",json={"text":"caption"}).status_code,403)
    def test_readonly_youtube_no_write(self):
        path=Path(self.tmp.name)/"video.mp4";path.write_bytes(b"fixture")
        created=self.client.post("/api/approvals",json={"action_type":"publish_post","platform":"youtube","title":"video","payload":{"text":"video","media":{"video_path":str(path),"title":"Title","description":"Description","privacy":"private"}}})
        aid=created.json()["id"]
        ok=self.client.post(f"/api/approvals/{aid}/action",json={"decision":"approve","actor":"owner"})
        self.assertEqual(ok.status_code,200,ok.text)
        async def forbidden(*args,**kwargs): self.fail("unexpected provider write")
        with patch.object(server,"_publish_via_provider",forbidden):
            self.cycle()
        row=next(x for x in self.queue() if x["id"]==aid)
        self.assertEqual(row["status"],"blocked_scope")
    def test_changed_account_blocks(self):
        server._queue_growth(self.pub)
        row=next(x for x in self.queue() if x["platform"]=="linkedin" and x["action_type"]=="publish_post")  # v1.9 native-video review leg also exists
        ok=self.client.post(f"/api/approvals/{row['id']}/action",json={"decision":"approve","actor":"owner"})
        self.assertEqual(ok.status_code,200,ok.text)
        with server.db() as c: c.execute("UPDATE connections SET account_id='different' WHERE provider='linkedin'")
        async def forbidden(*args,**kwargs): self.fail("unexpected provider write")
        with patch.object(server,"_publish_via_provider",forbidden):
            self.cycle()
        self.assertEqual(next(x for x in self.queue() if x["id"]==row["id"])["status"],"blocked_payload")
