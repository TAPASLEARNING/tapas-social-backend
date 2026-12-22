"""Approval-only cross-channel planning. Never calls provider APIs."""
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

CHANNELS = ('linkedin', 'youtube', 'instagram', 'substack', 'x')
MARKER = 'Tapas Advisory | Original resource: '
OWNERS = {'linkedin':'TAPAS_LINKEDIN_MEMBER_ID', 'youtube':'TAPAS_YOUTUBE_CHANNEL_ID', 'instagram':'TAPAS_INSTAGRAM_ACCOUNT_ID', 'substack':'TAPAS_SUBSTACK_HOST', 'x':'TAPAS_X_ACCOUNT_ID'}


def enabled(env):
    return env.get('TAPAS_GROWTH_DRAFTS_ENABLED', '').strip().lower() == 'true'


def owner(env, platform):
    return env.get(OWNERS.get(platform, ''), '').strip()


def source_ok(pub, env, now):
    p = pub.get('platform')
    if not enabled(env) or p not in CHANNELS or not owner(env,p) or pub.get('verified_owner') != owner(env,p):
        return False
    try:
        start = datetime.fromisoformat(env['TAPAS_GROWTH_SINCE'].replace('Z','+00:00'))
        published = datetime.fromisoformat(pub['published_at'].replace('Z','+00:00'))
        if start.tzinfo is None or published.tzinfo is None or not max(start,now-timedelta(days=7)) <= published <= now:
            return False
        url = urlsplit(pub['url'])
        if url.scheme != 'https' or url.username or url.password or url.port not in (None,443) or url.fragment:
            return False
        host, path = url.hostname, url.path
        pid = str(pub['external_id'])
        if p == 'youtube':
            valid = bool(re.fullmatch(r'[A-Za-z0-9_-]{11}',pid)) and pub['url'] == 'https://www.youtube.com/watch?v='+pid
        elif p == 'linkedin':
            valid = bool(re.fullmatch(r'urn:li:(share|ugcPost):[0-9]+',pid)) and pub['url'] == 'https://www.linkedin.com/feed/update/'+pid+'/'
        elif p == 'instagram':
            valid = host == 'www.instagram.com' and bool(re.fullmatch(r'/(p|reel|tv)/[A-Za-z0-9_-]+/?',path)) and not url.query
        elif p == 'x':
            valid = host == 'x.com' and bool(re.fullmatch(r'/i/web/status/[0-9]+',path)) and path.endswith('/'+pid) and not url.query
        else:
            valid = host == owner(env,p).lower() and path.startswith('/p/') and not url.query
        return valid and MARKER not in (pub.get('text') or '') and MARKER not in (pub.get('title') or '')
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


def plan(pub, env, now):
    if not source_ok(pub,env,now):
        return []
    title = ' '.join((pub.get('title') or '').split())[:150]
    if not title:
        return []
    text = title+'\n\n'+MARKER+pub['url']
    result = []
    for p in CHANNELS:
        if p == pub['platform']:
            continue
        mode = {'linkedin':'text_ready','youtube':'video_required','instagram':'image_required','substack':'manual_editor','x':'manual_no_cost'}[p]
        result.append({'platform':p,'mode':mode,'text':text,'source_platform':pub['platform'],'source_id':str(pub['external_id']),'source_url':pub['url'],'source_owner':pub['verified_owner'],'target_owner':owner(env,p),'paid':False,
                       'topic':pub.get('topic') or ''})
    # v1.9: LinkedIn short native-video leg. A YouTube flagship seeds an
    # additional LinkedIn leg that publishes the short video natively
    # (Ram's example workflow) instead of only linking to YouTube. It is a
    # distribution_review until a local video file is prepared into it.
    if pub['platform'] == 'youtube' and owner(env,'linkedin'):
        result.append({'platform':'linkedin','mode':'native_video_required','leg':'linkedin_native_video',
                       'text':text,'source_platform':pub['platform'],'source_id':str(pub['external_id']),
                       'source_url':pub['url'],'source_owner':pub['verified_owner'],
                       'target_owner':owner(env,'linkedin'),'paid':False,
                       'topic':pub.get('topic') or ''})
    return result


def enqueue(conn, pub, env, now, expires):
    tasks = plan(pub,env,now)
    if not tasks:
        return []
    conn.execute('''CREATE TABLE IF NOT EXISTS growth_distribution (
      source_platform TEXT NOT NULL, source_id TEXT NOT NULL, target TEXT NOT NULL,
      draft_id INTEGER NOT NULL UNIQUE, publish_id INTEGER UNIQUE,
      PRIMARY KEY(source_platform, source_id, target))''')
    # The caller uses one transaction; reserve the unique key before inserting approval.
    created = []
    for d in tasks:
        target=d['platform']+(':native_video' if d.get('leg')=='linkedin_native_video' else '')
        key=(d['source_platform'],d['source_id'],target)
        if conn.execute('SELECT 1 FROM growth_distribution WHERE source_platform=? AND source_id=? AND target=?',key).fetchone():
            continue
        action = 'publish_post' if d['mode']=='text_ready' and d['target_owner'] else 'distribution_review'
        payload = {'growth':d,'text':d['text'],'topic':d.get('topic') or '','destination':'member_profile' if d['platform']=='linkedin' else 'owned_account'}
        cur=conn.execute('''INSERT INTO approval_queue(action_type,platform,title,payload_json,proposed_by,status,risk_level,created_at,expires_at)
            VALUES(?,?,?,?,?,'pending_approval','Medium',?,?)''',(action,d['platform'],'Review distribution: '+d['platform'],json.dumps(payload),'growth-drafts',now.isoformat(),expires))
        aid=cur.lastrowid
        conn.execute('INSERT INTO growth_distribution VALUES(?,?,?,?,?)',(*key,aid,aid if action=='publish_post' else None))
        created.append(aid)
    return created


def fingerprint(provider, payload, account, media_digest=None):
    # Execution and seal are server-maintained fields, not approved content.
    clean={k:v for k,v in payload.items() if k not in {'execution','approval_seal'}}
    return hashlib.sha256(json.dumps([provider,account,clean,media_digest],sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()
