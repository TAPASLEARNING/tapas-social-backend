import sqlite3
import unittest
from datetime import datetime, timezone
from services.approved_growth import plan, enqueue, fingerprint, MARKER

class GrowthTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,15,10,tzinfo=timezone.utc)
        self.env={'TAPAS_GROWTH_DRAFTS_ENABLED':'true','TAPAS_GROWTH_SINCE':'2026-12-15T00:00:00Z','TAPAS_YOUTUBE_CHANNEL_ID':'owned','TAPAS_LINKEDIN_MEMBER_ID':'member','TAPAS_SUBSTACK_HOST':'ramchangereadyx.substack.com','TAPAS_INSTAGRAM_ACCOUNT_ID':'ig','TAPAS_X_ACCOUNT_ID':'123'}
        self.pub=dict(platform='youtube',external_id='abcdefghijk',verified_owner='owned',url='https://www.youtube.com/watch?v=abcdefghijk',title='ERP readiness',text='Guide',published_at='2026-12-15T09:00:00Z')
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE approval_queue(id INTEGER PRIMARY KEY, action_type,platform,title,payload_json,proposed_by,status,risk_level,created_at,expires_at)')
    def test_routes(self):
        self.assertEqual({x['platform'] for x in plan(self.pub,self.env,self.now)},{'linkedin','instagram','substack','x'})
        for p in plan(self.pub,self.env,self.now): self.assertFalse(p['paid'])
    def test_all_sources(self):
        sources=[('linkedin','urn:li:share:123','member','https://www.linkedin.com/feed/update/urn:li:share:123/'),('instagram','123','ig','https://www.instagram.com/p/abc/'),('substack','abc','ramchangereadyx.substack.com','https://ramchangereadyx.substack.com/p/abc'),('x','123','123','https://x.com/i/web/status/123')]
        for p,i,o,u in sources:
            self.assertEqual(len(plan(dict(self.pub,platform=p,external_id=i,verified_owner=o,url=u),self.env,self.now)),4)
    def test_gate(self):
        for changes in ({'verified_owner':'other'},{'published_at':'2026-12-14T09:00:00Z'},{'url':'https://evil.example/'},{'text':MARKER+'url'},{'published_at':None}):
            self.assertEqual(plan(dict(self.pub,**changes),self.env,self.now),[])
        self.assertEqual(plan(self.pub,{},self.now),[])
    def test_queue_and_dedupe(self):
        with self.db: self.assertEqual(len(enqueue(self.db,self.pub,self.env,self.now,'2026-12-16')),5)  # v1.9: + LinkedIn native-video leg
        with self.db: self.assertEqual(enqueue(self.db,self.pub,self.env,self.now,'2026-12-16'),[])
        rows=self.db.execute('SELECT platform,action_type,status FROM approval_queue').fetchall()
        self.assertIn(('linkedin','publish_post','pending_approval'),rows)
        self.assertTrue(all(r[2]=='pending_approval' for r in rows))
        self.assertTrue(all(r[1]=='distribution_review' for r in rows if r[0]!='linkedin'))
    def test_missing_target(self):
        del self.env['TAPAS_LINKEDIN_MEMBER_ID']
        with self.db: enqueue(self.db,self.pub,self.env,self.now,'2026-12-16')
        self.assertEqual(self.db.execute("SELECT action_type FROM approval_queue WHERE platform='linkedin'").fetchone()[0],'distribution_review')
    def test_seal(self):
        p={'text':'a','approval_seal':'old','execution':{}}
        a=fingerprint('linkedin',p,'member')
        self.assertEqual(a,fingerprint('linkedin',{'text':'a'},'member'))
        self.assertNotEqual(a,fingerprint('linkedin',{'text':'b'},'member'))
        self.assertNotEqual(a,fingerprint('linkedin',p,'other'))
        self.assertNotEqual(a,fingerprint('linkedin',p,'member','changed-media'))
