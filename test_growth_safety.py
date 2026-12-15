import json
import tempfile
import unittest
from pathlib import Path
from services.growth_safety import seal, verify, media_hash, diagnostics

class SafetyTests(unittest.TestCase):
    def test_video_content_bound(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'video.mp4'; path.write_bytes(b'approved bytes')
            env={'TAPAS_MEDIA_ROOT':root}
            p={'text':'body','media':{'title':'Title','description':'Description','privacy':'private','video_path':str(path)}}
            c={'status':'connected','account_id':'channel'}
            p['approval_seal']=seal('youtube',p,'body',c,env)
            self.assertTrue(verify('youtube',p,'body',c,env))
            path.write_bytes(b'changed bytes')
            self.assertFalse(verify('youtube',p,'body',c,env))
    def test_missing_video_metadata(self):
        with self.assertRaises(ValueError): media_hash('youtube',{'media':{}},'text',{})
    def test_page_refused(self):
        with self.assertRaises(ValueError): media_hash('linkedin',{'destination':'page'},'text',{})
    def test_instagram_host(self):
        p={'media':{'image_url':'https://assets.example.org/a.jpg'}}
        self.assertIsNone(media_hash('instagram',p,'caption',{'TAPAS_MEDIA_HOSTS':'assets.example.org'}))
        with self.assertRaises(ValueError): media_hash('instagram',p,'caption',{})
    def test_growth_owner_binding(self):
        p={'text':'body','growth':{'platform':'linkedin','target_owner':'a','paid':False}}
        c={'status':'connected','account_id':'a'}; env={'TAPAS_LINKEDIN_MEMBER_ID':'a'}
        p['approval_seal']=seal('linkedin',p,'body',c,env)
        self.assertTrue(verify('linkedin',p,'body',c,env))
        with self.assertRaises(ValueError): verify('linkedin',p,'body',{'status':'connected','account_id':'b'},env)
    def test_diagnostics(self):
        def row(i,dry,pid): return {'id':i,'platform':'linkedin','status':'executed','action_type':'publish_post','payload_json':json.dumps({'execution':{'provider':'linkedin','dry_run':dry,'post_id':pid,'last_error':'secret response'}})}
        d=diagnostics({},[row(1,True,'dry-run-1'),row(2,False,'urn:li:share:2'),row(3,False,None)],{})['linkedin']
        self.assertEqual(d['queue_counts']['simulated'],1)
        self.assertEqual(d['queue_counts']['provider_acknowledged'],1)
        self.assertEqual(d['queue_counts']['unverified_execution'],1)
        self.assertEqual(d['last_acknowledgement']['approval_id'],2)
        self.assertNotIn('secret response',str(d))
