"""Pure approval validation and evidence summaries; no provider writes."""
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit
from services.approved_growth import CHANNELS, fingerprint, owner

SCOPES = {'linkedin':'w_member_social','youtube':'https://www.googleapis.com/auth/youtube.upload','instagram':'instagram_business_content_publish','x':'tweet.write'}


def media_hash(provider, payload, text, env, digest=True):
    if not isinstance(payload,dict) or not isinstance(text,str) or not text.strip():
        raise ValueError('nonempty publication text required')
    if provider == 'linkedin' and (payload.get('destination','member_profile') != 'member_profile' or len(text)>3000):
        raise ValueError('only LinkedIn member posts are supported')
    media=payload.get('media') or {}
    if not isinstance(media,dict):
        raise ValueError('media must be an object')
    if provider == 'linkedin' and media.get('video_path'):
        # v1.9 native short-video leg: same approved-root + digest binding
        # as YouTube uploads, so the sealed file is the published file.
        if not env.get('TAPAS_MEDIA_ROOT') or not isinstance(media['video_path'],str) or not media['video_path'].strip():
            raise ValueError('approved media root and video required')
        root=Path(env['TAPAS_MEDIA_ROOT']).resolve(strict=True)
        path=Path(media['video_path']).resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file() or path.suffix.lower() not in ('.mp4','.mov') or not 0<path.stat().st_size<=int(env.get('TAPAS_MAX_UPLOAD_BYTES','524288000') or '524288000'):
            raise ValueError('invalid approved video')
        if digest:
            h=hashlib.sha256()
            with path.open('rb') as handle:
                for block in iter(lambda:handle.read(1024*1024),b''):
                    h.update(block)
            return h.hexdigest()
        return None
    if provider == 'youtube':
        title, description, privacy=media.get('title'),media.get('description'),media.get('privacy')
        if not isinstance(title,str) or not 0<len(title.strip())<=100 or len(title)>100 or not isinstance(description,str) or not description.strip() or len(description)>5000 or privacy not in ('public','private','unlisted'):
            raise ValueError('explicit video title, description and privacy required')
        if not env.get('TAPAS_MEDIA_ROOT') or not isinstance(media.get('video_path'),str) or not media['video_path'].strip():
            raise ValueError('approved media root and video required')
        root=Path(env['TAPAS_MEDIA_ROOT']).resolve(strict=True)
        path=Path(media['video_path']).resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file() or path.suffix.lower() not in ('.mp4','.mov','.webm') or not 0<path.stat().st_size<=int(env.get('TAPAS_MAX_UPLOAD_BYTES','524288000') or '524288000'):
            raise ValueError('invalid approved video')
        if digest:
            h=hashlib.sha256()
            with path.open('rb') as handle:
                for block in iter(lambda:handle.read(1024*1024),b''):
                    h.update(block)
            return h.hexdigest()
    elif provider == 'instagram':
        url=media.get('image_url')
        if not isinstance(url,str) or len(url)>2048 or '\\' in url or len(text)>2200:
            raise ValueError('invalid Instagram caption or image URL')
        p=urlsplit(url)
        hosts={v.strip().lower() for v in env.get('TAPAS_MEDIA_HOSTS','').split(',') if v.strip()}
        if p.scheme!='https' or p.hostname not in hosts or p.port not in (None,443) or p.username or p.password or p.fragment:
            raise ValueError('Instagram image must use an approved media host')
    elif provider == 'x' and len(text)>280:
        raise ValueError('X text exceeds conservative limit')
    return None


def seal(provider,payload,text,connection,env):
    account=str(connection.get('account_id') or '')
    if connection.get('status')!='connected' or not account:
        raise ValueError('connect destination before approving')
    g=payload.get('growth')
    if g is not None and (not isinstance(g,dict) or g.get('platform')!=provider or g.get('target_owner')!=account or owner(env,provider)!=account or g.get('paid') is not False):
        raise ValueError('growth destination identity mismatch')
    return {'account_id':account,'fingerprint':fingerprint(provider,payload,account,media_hash(provider,payload,text,env))}


def verify(provider,payload,text,connection,env):
    return isinstance(payload.get('approval_seal'),dict) and payload['approval_seal']==seal(provider,payload,text,connection,env)


def diagnostics(connections,rows,readiness):
    result={}
    for p in CHANNELS:
        c=connections.get(p) or {}
        counts=Counter(); confirmed=[]; failures=[]; retries=[]; valid=Counter()
        for row in rows:
            if row['platform'].strip().lower()!=p: continue
            counts[row['status']]+=1
            try: payload=json.loads(row.get('payload_json') or '{}')
            except (TypeError,ValueError): payload={}
            if not isinstance(payload,dict): payload={}
            e=payload.get('execution') or {}
            if not isinstance(e,dict): e={}
            if row['action_type']=='publish_post' and row['status'] in ('approved','pending_approval'):
                valid['sealed' if isinstance(payload.get('approval_seal'),dict) else 'not_sealed']+=1
            if row['status']=='executed' and row['action_type']=='publish_post':
                pid=e.get('post_id')
                if e.get('dry_run') is True: counts['simulated']+=1
                elif e.get('dry_run') is False and e.get('provider')==p and isinstance(pid,str) and re.fullmatch(r'[A-Za-z0-9:_-]{1,300}',pid) and not pid.startswith('dry-run-'):
                    counts['provider_acknowledged']+=1
                    confirmed.append({'approval_id':row['id'],'post_id':pid,'at':e.get('executed_at')})
                else: counts['unverified_execution']+=1
            if e.get('last_error'): failures.append({'approval_id':row['id'],'at':e.get('failed_at') or e.get('attempted_at'),'reason':'provider_failure'})
            if row['status']=='approved' and e.get('status')=='retry_scheduled': retries.append({'approval_id':row['id'],'next_attempt_at':e.get('next_attempt_at'),'attempts':e.get('attempts')})
        scopes=str(c.get('scopes') or '').replace(',',' ').split()
        required=SCOPES.get(p)
        result[p]={'connection_status':c.get('status','not_connected'),'account_id':c.get('account_id'),'reported_scopes':scopes,'missing_scopes':[required] if required and required not in scopes else [],'readiness':readiness.get(p),'queue_counts':dict(counts),'approval_seals':dict(valid),'last_acknowledgement':max(confirmed,key=lambda x:(str(x['at'] or ''),x['approval_id']),default=None),'last_error':max(failures,key=lambda x:(str(x['at'] or ''),x['approval_id']),default=None),'retries':retries,'audience_growth':'not_verified_by_publication','paid_promotion_enabled':False}
    return result
