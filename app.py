# Cuepost: a small scheduler. Videos, the post list and platform logins live in Google Drive;
# at post time each video is streamed from Drive to Instagram, Facebook, TikTok and YouTube.
#   python app.py               -> the page at http://localhost:8792 (and posts while it runs, unless online posting is on)
#   python app.py --once        -> post whatever is due, then exit (what GitHub Actions runs every 5 minutes)
#   python app.py --push-secrets -> copy the keys the online poster needs into the GitHub repo's secrets
import hashlib, http.server, json, os, re, secrets, subprocess, sys, threading, time, traceback, urllib.error, urllib.parse, urllib.request, uuid, webbrowser
from datetime import datetime, timezone

D = os.path.dirname(os.path.abspath(__file__))
PORT = 8792
BASE = f'http://localhost:{PORT}'
ORIGINS = {BASE, f'http://127.0.0.1:{PORT}'}
GRAPH = 'https://graph.facebook.com/v25.0'
CFG_FILE, TOK_FILE = os.path.join(D, 'config.json'), os.path.join(D, 'tokens.json')
FOLDER = 'Cuepost'
lock = threading.RLock()
pending_oauth = {}  # state -> (kind, pkce verifier)


# ---------- small helpers ----------
def now(): return datetime.now(timezone.utc)
def iso(t): return t.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
def parse(s):
    t = datetime.fromisoformat(s.replace('Z', '+00:00'))
    return t if t.tzinfo else t.astimezone()  # a time without a zone means this PC's local time

def load(path, default):
    try:
        with open(path, encoding='utf-8') as f: return json.load(f)
    except FileNotFoundError: return default

def save(path, data):
    with open(path + '.tmp', 'w', encoding='utf-8') as f: json.dump(data, f, indent=1)
    os.replace(path + '.tmp', path)

CFG_FIELDS = ('google_client_id', 'google_client_secret', 'meta_app_id', 'meta_app_secret', 'meta_config_id',
              'tiktok_client_key', 'tiktok_client_secret', 'github_repo')
SECRET_FIELDS = {'google_client_secret', 'meta_app_secret', 'tiktok_client_secret'}  # never sent back to the page
CFG = load(CFG_FILE, {})
for _k in ('google_client_id', 'google_client_secret', 'meta_app_id', 'meta_app_secret', 'tiktok_client_key', 'tiktok_client_secret'):
    if os.environ.get(_k.upper()): CFG[_k] = os.environ[_k.upper()]  # GitHub secrets arrive as env vars
CLOUD = os.environ.get('GITHUB_ACTIONS') == 'true'
ONLINE = bool(CFG.get('github_repo'))  # on the PC: GitHub does the posting, so the PC must not post too
TOK = {'drive': load(TOK_FILE, {}).get('drive'), 'channels': {}}
if os.environ.get('GOOGLE_DRIVE_REFRESH_TOKEN'): TOK['drive'] = {'refresh_token': os.environ['GOOGLE_DRIVE_REFRESH_TOKEN']}

def save_drive_login():
    """Only the Drive login is kept on the PC. Platform logins live in Drive's hidden app folder so the online poster can use them."""
    if not CLOUD: save(TOK_FILE, {'drive': TOK['drive']})

class ApiError(Exception): pass

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a): return None  # Drive answers 308 mid-upload; we want it, not a redirect
_opener = urllib.request.build_opener(_NoRedirect)

def req(method, url, data=None, headers=None, form=None, js=None, ok=(200, 201, 204), timeout=120, stream=False):
    """HTTP call. Returns (status, headers, parsed body) or the open response when stream=True."""
    headers = dict(headers or {})
    if form is not None:
        data = urllib.parse.urlencode(form).encode(); headers['Content-Type'] = 'application/x-www-form-urlencoded'
    if js is not None:
        data = json.dumps(js).encode(); headers.setdefault('Content-Type', 'application/json; charset=UTF-8')
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        resp = _opener.open(r, timeout=timeout)
    except urllib.error.HTTPError as e:
        resp = e
    if resp.status not in ok:
        body = resp.read().decode('utf-8', 'replace')[:1500]
        raise ApiError(f'{method} {url.split("?")[0]} -> {resp.status}: {body}')
    if stream: return resp
    raw = resp.read()
    try: body = json.loads(raw) if raw else {}
    except ValueError: body = raw.decode('utf-8', 'replace')
    return resp.status, resp.headers, body


# ---------- Google (Drive + YouTube share one OAuth client) ----------
GOOGLE_SCOPES = {
    'drive': 'https://www.googleapis.com/auth/drive.file https://www.googleapis.com/auth/drive.appdata openid email',
    'youtube': 'https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly',
}

def google_token(entry):
    if entry.get('expires', 0) < time.time() + 120:
        _, _, b = req('POST', 'https://oauth2.googleapis.com/token', form={
            'client_id': CFG['google_client_id'], 'client_secret': CFG['google_client_secret'],
            'refresh_token': entry['refresh_token'], 'grant_type': 'refresh_token'})
        entry['access_token'], entry['expires'] = b['access_token'], time.time() + b['expires_in']
    return entry['access_token']

def gauth(): return {'Authorization': 'Bearer ' + google_token(TOK['drive'])}

def drive_find_or_create(name, parent=None, mime='application/vnd.google-apps.folder'):
    q = f"name='{name}' and trashed=false" + (f" and '{parent}' in parents" if parent else '')
    _, _, b = req('GET', 'https://www.googleapis.com/drive/v3/files?' + urllib.parse.urlencode({'q': q, 'fields': 'files(id)'}), headers=gauth())
    if b['files']: return b['files'][0]['id']
    meta = {'name': name, 'mimeType': mime, **({'parents': [parent]} if parent else {})}
    _, _, b = req('POST', 'https://www.googleapis.com/drive/v3/files?fields=id', js=meta, headers=gauth())
    return b['id']

def drive_json_file(name, parent, default):
    params = {'q': f"name='{name}' and trashed=false and '{parent}' in parents", 'fields': 'files(id)'}
    if parent == 'appDataFolder': params['spaces'] = 'appDataFolder'
    _, _, b = req('GET', 'https://www.googleapis.com/drive/v3/files?' + urllib.parse.urlencode(params), headers=gauth())
    if b['files']: return b['files'][0]['id']
    _, _, b = req('POST', 'https://www.googleapis.com/drive/v3/files?fields=id', js={'name': name, 'parents': [parent], 'mimeType': 'application/json'}, headers=gauth())
    write_json(b['id'], default)
    return b['id']

def read_json(fid, default):
    _, _, b = req('GET', f'https://www.googleapis.com/drive/v3/files/{fid}?alt=media', headers=gauth())
    return b if isinstance(b, dict) and b else default

def write_json(fid, data):
    req('PATCH', f'https://www.googleapis.com/upload/drive/v3/files/{fid}?uploadType=media',
        data=json.dumps(data, indent=1).encode(), headers={**gauth(), 'Content-Type': 'application/json'})

def drive_setup():
    d = TOK['drive']
    d['folder'] = drive_find_or_create(FOLDER)
    d['media_folder'] = drive_find_or_create('media', d['folder'])
    d['posts_file'] = drive_json_file('posts.json', d['folder'], {'posts': []})
    d['channels_file'] = drive_json_file('channels.json', 'appDataFolder', {'channels': {}})  # hidden, only this app can read it
    save_drive_login()

def drive_upload_stream(name, mime, size, read):
    """Resumable upload into Drive's media folder, 8 MiB at a time. read(n) returns the next n bytes."""
    _, h, _ = req('POST', 'https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&fields=id,name,size',
                  js={'name': name, 'parents': [TOK['drive']['media_folder']]},
                  headers={**gauth(), 'X-Upload-Content-Type': mime, 'X-Upload-Content-Length': str(size)})
    url, sent, CH = h['Location'], 0, 32 * 256 * 1024  # Drive chunks must be multiples of 256 KiB
    while True:
        chunk = read(min(CH, size - sent))
        if not chunk: raise ApiError('upload stream ended early')
        end = sent + len(chunk) - 1
        rng = f'bytes {sent}-{end}/{size}'
        status, _, b = req('PUT', url, data=chunk, headers={'Content-Range': rng, 'Content-Length': str(len(chunk))}, ok=(200, 201, 308), timeout=600)
        sent += len(chunk)
        if status != 308: return {'id': b['id'], 'name': b['name'], 'size': int(b['size']), 'mime': mime}

def drive_open(file_id):
    return req('GET', f'https://www.googleapis.com/drive/v3/files/{file_id}?alt=media', headers=gauth(), stream=True, timeout=600)


# ---------- posts and logins in Drive ----------
# shortcut: Drive has no compare-and-swap, so every change re-reads, edits and writes back right away.
# Two writes in the same instant could still lose one; fine for one person, use a database if that ever bites.
def change_posts(fn):
    with lock:
        db = read_json(TOK['drive']['posts_file'], {'posts': []})
        out = fn(db['posts'])
        write_json(TOK['drive']['posts_file'], db)
        return out

def read_posts(): return read_json(TOK['drive']['posts_file'], {'posts': []})['posts']

def load_channels():
    with lock:
        TOK['channels'] = read_json(TOK['drive']['channels_file'], {'channels': {}})['channels']
        for k, c in TOK['channels'].items(): c['key'] = k

def change_channels(fn):
    with lock:
        load_channels(); fn(TOK['channels'])
        write_json(TOK['drive']['channels_file'], {'channels': TOK['channels']})

STALE = 75 * 60  # longer than the online poster's 60 minute limit

def recover(posts, t):
    """A post left mid-publish (crash, PC off, timeout) may already be live somewhere: never auto-repost it."""
    for p in posts:
        if p['status'] == 'publishing' and (t - parse(p.get('claimed', p['at']))).total_seconds() > STALE:
            for k in p['channels']:
                p['results'].setdefault(k, {'ok': False, 'msg': 'Posting was interrupted. Check the platform, then use Retry if it is missing.'})
            p['status'] = summarize(p)

def summarize(p):
    oks = [p['results'].get(k, {}).get('ok') for k in p['channels']]
    return 'done' if all(oks) else 'failed' if not any(oks) else 'partial'

def due(posts, t):
    return [p for p in posts if p['status'] == 'scheduled' and parse(p['at']) <= t]


# ---------- platforms ----------
def tiktok_chunks(size):
    """TikTok: one chunk up to 64 MB; otherwise 10 MB chunks with the remainder folded into the last."""
    if size <= 64 * 1024 * 1024: return size, 1
    c = 10 * 1024 * 1024
    return c, size // c

def caption(p, ch):
    """This account's caption: its own if set, else the shared one. Facebook tags go on the end as hashtags."""
    c = (p.get('captions') or {}).get(ch.get('key')) or p['caption']
    tags = ' '.join(t if t.startswith('#') else '#' + t for t in (p.get('fb_tags') or '').replace(',', ' ').split())
    return (c + '\n\n' + tags).strip() if ch.get('type') == 'facebook' and tags else c

def youtube_thumbnail(auth, vid, thumb):
    """YouTube only keeps a custom thumbnail once the video has processed, so wait for that first (up to ~5 min)."""
    for _ in range(30):
        _, _, v = req('GET', f'https://www.googleapis.com/youtube/v3/videos?part=status,processingDetails&id={vid}', headers=auth)
        it = (v.get('items') or [{}])[0]
        if it.get('status', {}).get('uploadStatus') != 'uploaded' or it.get('processingDetails', {}).get('processingStatus') == 'succeeded': break
        time.sleep(10)
    req('POST', f'https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={vid}&uploadType=media', data=drive_open(thumb['id']),
        headers={**auth, 'Content-Type': thumb['mime'], 'Content-Length': str(thumb['size'])}, timeout=300)

def publish_youtube(ch, p):
    text = caption(p, ch)
    title = (p.get('yt_title') or text.split('\n')[0] or p['media']['name']).strip()[:100]
    auth = {'Authorization': 'Bearer ' + google_token(ch)}
    _, h, _ = req('POST', 'https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status',
                  js={'snippet': {'title': title, 'description': text[:5000], 'categoryId': '22'},
                      'status': {'privacyStatus': 'public', 'selfDeclaredMadeForKids': False}},
                  headers={**auth, 'X-Upload-Content-Length': str(p['media']['size']), 'X-Upload-Content-Type': p['media']['mime']})
    _, _, b = req('PUT', h['Location'], data=drive_open(p['media']['id']),
                  headers={**auth, 'Content-Length': str(p['media']['size']), 'Content-Type': p['media']['mime']}, timeout=1800)
    url = f"https://youtube.com/shorts/{b['id']}"
    if p.get('thumb'):
        try: youtube_thumbnail(auth, b['id'], p['thumb'])
        except Exception as e:
            hint = ' Custom thumbnails need a phone-verified channel: youtube.com/verify.' if 'forbidden' in str(e).lower() or '403' in str(e) else ''
            return url, f'Posted, but the thumbnail was not set.{hint} ({str(e)[:200]})'
    return url

def multipart(fields, name, filename, mime, data):
    b = uuid.uuid4().hex
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items()]
    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\nContent-Type: {mime}\r\n\r\n'.encode() + data + f'\r\n--{b}--\r\n'.encode())
    return b''.join(parts), {'Content-Type': f'multipart/form-data; boundary={b}'}

def meta_cover_url(tok, thumb):
    """Instagram fetches a cover image from a public URL. Park the image on the Page as a hidden, temporary photo and use its Facebook address."""
    _, _, me = req('GET', f'{GRAPH}/me?fields=id&access_token={tok}')  # a Page token's "me" is the Page
    body, h = multipart({'published': 'false', 'temporary': 'true', 'access_token': tok}, 'source', thumb['name'], thumb['mime'], drive_open(thumb['id']).read())
    _, _, ph = req('POST', f"{GRAPH}/{me['id']}/photos", data=body, headers=h)
    _, _, im = req('GET', f"{GRAPH}/{ph['id']}?fields=images&access_token={tok}")
    return max(im['images'], key=lambda i: i.get('width', 0))['source'], ph['id']

def publish_instagram(ch, p):
    tok, size, note, photo = ch['token'], p['media']['size'], '', None
    cover = {'thumb_offset': str(p['cover_ms'])} if p.get('cover_ms') is not None else {}
    if p.get('thumb'):
        try: url, photo = meta_cover_url(tok, p['thumb']); cover = {'cover_url': url}
        except Exception as e: note = f'Posted, but the cover image was not set ({str(e)[:200]})'
    _, _, c = req('POST', f"{GRAPH}/{ch['id']}/media", form={'media_type': 'REELS', 'upload_type': 'resumable', 'caption': caption(p, ch), 'access_token': tok, **cover})
    req('POST', c.get('uri') or f"https://rupload.facebook.com/ig-api-upload/v25.0/{c['id']}", data=drive_open(p['media']['id']),
        headers={'Authorization': 'OAuth ' + tok, 'offset': '0', 'file_size': str(size), 'Content-Length': str(size)}, timeout=1800)
    for _ in range(120):  # Instagram processes the video before it can be published (up to ~10 min)
        _, _, s = req('GET', f"{GRAPH}/{c['id']}?fields=status_code,status&access_token={tok}")
        if s.get('status_code') == 'FINISHED': break
        if s.get('status_code') in ('ERROR', 'EXPIRED'): raise ApiError(f"Instagram rejected the video: {s.get('status')}")
        time.sleep(5)
    else: raise ApiError('Instagram took over 10 minutes to process the video')
    _, _, m = req('POST', f"{GRAPH}/{ch['id']}/media_publish", form={'creation_id': c['id'], 'access_token': tok})
    if photo:
        try: req('DELETE', f'{GRAPH}/{photo}?access_token={tok}')  # the hidden helper photo is no longer needed
        except Exception: pass
    _, _, l = req('GET', f"{GRAPH}/{m['id']}?fields=permalink&access_token={tok}")
    return (l.get('permalink', ''), note) if note else l.get('permalink', '')

def publish_facebook(ch, p):
    tok, size = ch['token'], p['media']['size']
    _, _, s = req('POST', f"{GRAPH}/{ch['id']}/video_reels", form={'upload_phase': 'start', 'access_token': tok})
    req('POST', f"https://rupload.facebook.com/video-upload/v25.0/{s['video_id']}", data=drive_open(p['media']['id']),
        headers={'Authorization': 'OAuth ' + tok, 'offset': '0', 'file_size': str(size), 'Content-Length': str(size), 'Content-Type': 'application/octet-stream'}, timeout=1800)
    req('POST', f"{GRAPH}/{ch['id']}/video_reels", form={'upload_phase': 'finish', 'video_id': s['video_id'], 'video_state': 'PUBLISHED',
                                                          'description': caption(p, ch), 'access_token': tok,
                                                          **({'title': p['fb_title']} if p.get('fb_title') else {})})
    url = f"https://www.facebook.com/reel/{s['video_id']}"
    if p.get('thumb'):
        body, h = multipart({'is_preferred': 'true', 'access_token': tok}, 'source', p['thumb']['name'], p['thumb']['mime'], drive_open(p['thumb']['id']).read())
        try: req('POST', f"{GRAPH}/{s['video_id']}/thumbnails", data=body, headers=h)
        except Exception as e:
            hint = ' Reconnect Facebook in Cuepost once to allow covers.' if '(#200)' in str(e) or '(#10)' in str(e) or 'permission' in str(e).lower() else ''
            return url, f'Posted, but the cover image was not set.{hint} ({str(e)[:200]})'
    return url

def tiktok_token(ch):
    if ch.get('expires', 0) < time.time() + 120:
        _, _, b = req('POST', 'https://open.tiktokapis.com/v2/oauth/token/', form={
            'client_key': CFG['tiktok_client_key'], 'client_secret': CFG['tiktok_client_secret'],
            'grant_type': 'refresh_token', 'refresh_token': ch['refresh_token']})
        if 'access_token' not in b: raise ApiError(f'TikTok login expired, reconnect it: {b}')
        ch.update(access_token=b['access_token'], refresh_token=b['refresh_token'], expires=time.time() + b['expires_in'])
        change_channels(lambda chs: chs[ch['key']].update(ch))  # TikTok may rotate the refresh token, so save it at once
    return ch['access_token']

def publish_tiktok(ch, p):
    auth = {'Authorization': 'Bearer ' + tiktok_token(ch)}
    _, _, ci = req('POST', 'https://open.tiktokapis.com/v2/post/publish/creator_info/query/', js={}, headers=auth)
    opts = ci['data']['privacy_level_options']  # unaudited apps only get SELF_ONLY
    size = p['media']['size']; chunk, count = tiktok_chunks(size)
    _, _, b = req('POST', 'https://open.tiktokapis.com/v2/post/publish/video/init/', headers=auth, js={
        'post_info': {'title': caption(p, ch)[:2200], 'privacy_level': 'PUBLIC_TO_EVERYONE' if 'PUBLIC_TO_EVERYONE' in opts else opts[0],
                      **({'video_cover_timestamp_ms': int(p['cover_ms'])} if p.get('cover_ms') is not None else {})},
        'source_info': {'source': 'FILE_UPLOAD', 'video_size': size, 'chunk_size': chunk, 'total_chunk_count': count}})
    pid, url, src = b['data']['publish_id'], b['data']['upload_url'], drive_open(p['media']['id'])
    for i in range(count):
        start = i * chunk; end = size - 1 if i == count - 1 else start + chunk - 1
        data = src.read(end - start + 1)
        req('PUT', url, data=data, headers={'Content-Range': f'bytes {start}-{end}/{size}', 'Content-Type': p['media']['mime'],
                                           'Content-Length': str(len(data))}, ok=(200, 201, 206), timeout=600)
    for _ in range(60):
        _, _, s = req('POST', 'https://open.tiktokapis.com/v2/post/publish/status/fetch/', js={'publish_id': pid}, headers=auth)
        st = s['data'].get('status')
        if st == 'PUBLISH_COMPLETE': break
        if st == 'FAILED': raise ApiError(f"TikTok failed: {s['data'].get('fail_reason')}")
        time.sleep(5)
    else:
        return f"https://www.tiktok.com/@{ch.get('username', '')}", 'Sent, but TikTok was still processing after 5 minutes. Check the TikTok app.'
    url = f"https://www.tiktok.com/@{ch.get('username', '')}"
    return url if 'PUBLIC_TO_EVERYONE' in opts else (url, 'Posted as private: TikTok has not audited your app yet')

PUBLISH = {'youtube': publish_youtube, 'instagram': publish_instagram, 'facebook': publish_facebook, 'tiktok': publish_tiktok}

def store(p):
    def f(posts):
        for x in posts:
            if x['id'] == p['id']:
                x['results'], x['status'] = p['results'], p['status']
                if p.get('done_at'): x['done_at'] = p['done_at']
    try: change_posts(f)
    except Exception as e: print('Could not save the result to Drive:', e)

def run_post(p):
    for k in p['channels']:
        if p['results'].get(k, {}).get('ok'): continue
        ch = TOK['channels'].get(k)
        try:
            if not ch: raise ApiError('This account was disconnected')
            r = PUBLISH[ch['type']](ch, p)
            url, msg = r if isinstance(r, tuple) else (r, 'Posted')
            p['results'][k] = {'ok': True, 'msg': msg, 'url': url}
        except Exception as e:
            traceback.print_exc()
            p['results'][k] = {'ok': False, 'msg': str(e)[:600]}
        store(p)
    p['status'] = summarize(p)
    if p['status'] == 'done': p['done_at'] = iso(now())
    store(p)

def claim_due():
    """Mark due posts as 'publishing' in Drive before touching any platform, so nobody else picks them up."""
    t = now()
    def f(posts):
        recover(posts, t)
        todo = due(posts, t)
        for p in todo: p['status'], p['claimed'] = 'publishing', iso(t)
        return json.loads(json.dumps(todo))
    return change_posts(f)

def run_due():
    load_channels()
    for p in claim_due():
        print('Posting', p['id'], 'to', len(p['channels']), 'account(s)')
        run_post(p)
    global last_clean
    if time.time() - last_clean > 600:  # the PC checks every 30 s; trashing old videos every 10 min is plenty
        last_clean = time.time()
        try: trash_posted()
        except Exception: traceback.print_exc()

last_clean = 0
KEEP = 24 * 3600

def trash_posted():
    """Move a video (and its thumbnail) to Drive trash 24 hours after its post went out everywhere.
    A file any other post still needs (scheduled, failed, partly posted, or posted less than 24 hours ago) is left alone."""
    with lock:
        db = read_json(TOK['drive']['posts_file'], {'posts': []})
        if not db.get('settings', {}).get('trash_after_24h', True): return []
        t, gone = now(), []
        old = lambda p: p['status'] == 'done' and (t - parse(p.get('done_at') or p['at'])).total_seconds() > KEEP
        files = lambda p: [f['id'] for f in (p.get('media'), p.get('thumb')) if f and f.get('id')]
        needed = {i for p in db['posts'] if not old(p) for i in files(p)}
        for p in db['posts']:
            if not old(p) or p.get('trashed') or any(i in needed for i in files(p)): continue  # mark it only once its video is really gone
            try:
                for i in files(p):
                    if i not in gone:
                        req('PATCH', f'https://www.googleapis.com/drive/v3/files/{i}', js={'trashed': True}, headers=gauth(), ok=(200, 404))
                        gone.append(i)
                p['trashed'] = iso(t)
            except Exception as e: print('Could not move a posted video to the trash:', e)  # tried again next time
        if any(p.get('trashed') == iso(t) for p in db['posts']): write_json(TOK['drive']['posts_file'], db)
        if gone: print('Moved', len(gone), 'posted file(s) to Google Drive trash')
        return gone

def trash_unused(p):
    """A deleted post's video and thumbnail go to Drive trash, unless another post still uses them."""
    if p.get('trashed'): return []  # the 24-hour cleanup already did it
    files = [f['id'] for f in (p.get('media'), p.get('thumb')) if f and f.get('id')]
    used = {f['id'] for x in read_posts() if not x.get('trashed') for f in (x.get('media'), x.get('thumb')) if f and f.get('id')}
    gone = []
    for i in files:
        if i in used or i in gone: continue
        try:
            req('PATCH', f'https://www.googleapis.com/drive/v3/files/{i}', js={'trashed': True}, headers=gauth(), ok=(200, 404))
            gone.append(i)
        except Exception as e: print('Could not move the deleted post\'s video to the trash:', e)
    return gone

storage_cache = [0, None]

def storage(fresh=False):
    """Google Drive space: the account's used and total, what sits in the trash, and Cuepost's own media folder. Cached 5 min."""
    if not fresh and storage_cache[1] and time.time() - storage_cache[0] < 300: return storage_cache[1]
    _, _, a = req('GET', 'https://www.googleapis.com/drive/v3/about?fields=storageQuota', headers=gauth())
    q, used, token = a['storageQuota'], 0, ''
    while True:  # drive.file only lists files Cuepost made, which is exactly what we want to count
        qs = urllib.parse.urlencode({'q': f"'{TOK['drive']['media_folder']}' in parents and trashed=false", 'fields': 'nextPageToken,files(size)', 'pageSize': 1000, **({'pageToken': token} if token else {})})
        _, _, b = req('GET', f'https://www.googleapis.com/drive/v3/files?{qs}', headers=gauth())
        used += sum(int(f.get('size', 0)) for f in b.get('files', []))
        token = b.get('nextPageToken')
        if not token: break
    limit = int(q['limit']) if q.get('limit') else None  # no limit means unlimited storage
    out = {'used': int(q.get('usage', 0)), 'limit': limit, 'trash': int(q.get('usageInDriveTrash', 0)), 'cuepost': used,
           'percent': round(int(q.get('usage', 0)) / limit * 100, 1) if limit else None}
    storage_cache[:] = [time.time(), out]
    return out

def set_settings(body):
    def f(db):
        st = db.setdefault('settings', {})
        if 'trash_after_24h' in body: st['trash_after_24h'] = bool(body['trash_after_24h'])
    with lock:
        db = read_json(TOK['drive']['posts_file'], {'posts': []}); f(db)
        write_json(TOK['drive']['posts_file'], db)

def scheduler():
    while True:
        try:
            if not ONLINE and (TOK.get('drive') or {}).get('posts_file'): run_due()
        except Exception: traceback.print_exc()
        time.sleep(30)

def save_config(body):
    """Setup screen: blank secret fields keep the saved value, so the page never needs to see a secret."""
    global ONLINE
    new = dict(CFG)
    for k in CFG_FIELDS:
        if k not in body: continue
        v = str(body[k]).strip()
        if k in SECRET_FIELDS and not v: continue
        new[k] = v
    if new.get('github_repo') and not re.fullmatch(r'[\w.-]+/[\w.-]+', new['github_repo']):
        raise ApiError('GitHub repo should look like name/repo, for example SanketParab3004/Cuepost')
    save(CFG_FILE, new); CFG.clear(); CFG.update(new)
    ONLINE = bool(CFG.get('github_repo'))
    if ONLINE and TOK.get('drive'):
        try: return 'Keys saved and sent to GitHub.' if push_secrets() else ''
        except Exception as e: return f'Keys saved, but sending them to GitHub failed: {e}'
    return 'Keys saved.' + (' They go to GitHub when you connect Google Drive.' if ONLINE else '')

def public_config():
    example = load(os.path.join(D, 'config.example.json'), {})  # pre-fills the Meta app ID
    return {**{k: CFG.get(k) or example.get(k, '') if k != 'github_repo' else CFG.get(k, '') for k in CFG_FIELDS if k not in SECRET_FIELDS},
            **{k + '_set': bool(CFG.get(k)) for k in SECRET_FIELDS},
            'redirects': {p: f'{BASE}/oauth/{p}' for p in ('google', 'meta', 'tiktok')},
            'mcp': {'python': sys.executable, 'server': os.path.join(D, 'mcp_server.py')}}

def github(*args):
    return subprocess.run(['gh', *args, '-R', CFG['github_repo']], capture_output=True, text=True, timeout=60)

def push_secrets():
    """The online poster only needs the Drive login and the app keys; platform logins it reads from Drive."""
    vals = {'GOOGLE_DRIVE_REFRESH_TOKEN': TOK['drive']['refresh_token'],
            **{k.upper(): CFG[k] for k in ('google_client_id', 'google_client_secret', 'tiktok_client_key', 'tiktok_client_secret') if CFG.get(k)}}
    for name, v in vals.items():
        r = subprocess.run(['gh', 'secret', 'set', name, '-R', CFG['github_repo']], input=v, capture_output=True, text=True, timeout=60)
        if r.returncode: raise ApiError(f'Could not save {name} to GitHub: {r.stderr.strip()}')
    return list(vals)


# ---------- OAuth ----------
def auth_url(kind):
    state = secrets.token_urlsafe(16); verifier = None
    if kind in ('drive', 'youtube'):
        url = 'https://accounts.google.com/o/oauth2/v2/auth?' + urllib.parse.urlencode({
            'client_id': CFG['google_client_id'], 'redirect_uri': BASE + '/oauth/google', 'response_type': 'code',
            'scope': GOOGLE_SCOPES[kind], 'access_type': 'offline', 'prompt': 'consent select_account', 'state': state})
    elif kind == 'meta':
        url = f'https://www.facebook.com/v25.0/dialog/oauth?' + urllib.parse.urlencode({
            'client_id': CFG['meta_app_id'], 'redirect_uri': BASE + '/oauth/meta', 'state': state,
            # Facebook Login for Business picks permissions from a configuration; classic Facebook Login uses scope
            **({'config_id': CFG['meta_config_id']} if CFG.get('meta_config_id') else
               {'scope': 'pages_show_list,pages_read_engagement,pages_manage_posts,pages_read_user_content,pages_manage_engagement,business_management,instagram_basic,instagram_content_publish'})})
    elif kind == 'tiktok':
        verifier = secrets.token_urlsafe(48)
        url = 'https://www.tiktok.com/v2/auth/authorize/?' + urllib.parse.urlencode({
            'client_key': CFG['tiktok_client_key'], 'response_type': 'code', 'scope': 'user.info.basic,user.info.profile,video.publish',
            'redirect_uri': BASE + '/oauth/tiktok', 'state': state,
            'code_challenge': hashlib.sha256(verifier.encode()).hexdigest(), 'code_challenge_method': 'S256'})  # TikTok wants hex, not base64url
    else: raise ApiError('unknown account type')
    pending_oauth[state] = (kind, verifier)
    return url

def oauth_callback(provider, q):
    if 'error' in q: raise ApiError(q.get('error_description', q['error']))
    kind, verifier = pending_oauth.pop(q.get('state', ''), (None, None))
    if not kind: raise ApiError('Login link expired or was not started here. Try Connect again.')
    code = q['code']
    if provider == 'google':
        _, _, b = req('POST', 'https://oauth2.googleapis.com/token', form={
            'code': code, 'client_id': CFG['google_client_id'], 'client_secret': CFG['google_client_secret'],
            'redirect_uri': BASE + '/oauth/google', 'grant_type': 'authorization_code'})
        if 'refresh_token' not in b: raise ApiError('Google sent no refresh token. Remove the app at myaccount.google.com/permissions and connect again.')
        entry = {'refresh_token': b['refresh_token'], 'access_token': b['access_token'], 'expires': time.time() + b['expires_in']}
        if kind == 'drive':
            _, _, u = req('GET', 'https://openidconnect.googleapis.com/v1/userinfo', headers={'Authorization': 'Bearer ' + b['access_token']})
            entry['email'] = u.get('email', '')
            with lock: TOK['drive'] = entry
            drive_setup(); load_channels()
            if ONLINE:  # the online poster needs the new Drive login
                try: push_secrets()
                except Exception as e: print('Run "python app.py --push-secrets" later:', e)
        else:
            _, _, c = req('GET', 'https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true', headers={'Authorization': 'Bearer ' + b['access_token']})
            if not c.get('items'): raise ApiError('That Google account has no YouTube channel.')
            it = c['items'][0]
            change_channels(lambda chs: chs.update({'yt:' + it['id']: {'type': 'youtube', 'name': it['snippet']['title'], **entry}}))
    elif provider == 'meta':
        a, s = CFG['meta_app_id'], CFG['meta_app_secret']
        _, _, b = req('GET', f'{GRAPH}/oauth/access_token?' + urllib.parse.urlencode({'client_id': a, 'client_secret': s, 'redirect_uri': BASE + '/oauth/meta', 'code': code}))
        _, _, b = req('GET', f'{GRAPH}/oauth/access_token?' + urllib.parse.urlencode({'grant_type': 'fb_exchange_token', 'client_id': a, 'client_secret': s, 'fb_exchange_token': b['access_token']}))
        _, _, pages = req('GET', f"{GRAPH}/me/accounts?fields=id,name,access_token,instagram_business_account{{id,username}}&limit=100&access_token={b['access_token']}")
        if not pages.get('data'): raise ApiError('No Facebook Pages found. Instagram posting needs a Professional Instagram account linked to a Facebook Page.')
        def add(chs):
            for pg in pages['data']:  # page tokens from a long-lived user token do not expire
                chs['fb:' + pg['id']] = {'type': 'facebook', 'id': pg['id'], 'name': pg['name'], 'token': pg['access_token']}
                ig = pg.get('instagram_business_account')
                if ig: chs['ig:' + ig['id']] = {'type': 'instagram', 'id': ig['id'], 'name': '@' + ig.get('username', ig['id']), 'token': pg['access_token']}
        change_channels(add)
    elif provider == 'tiktok':
        _, _, b = req('POST', 'https://open.tiktokapis.com/v2/oauth/token/', form={
            'client_key': CFG['tiktok_client_key'], 'client_secret': CFG['tiktok_client_secret'], 'code': code,
            'grant_type': 'authorization_code', 'redirect_uri': BASE + '/oauth/tiktok', 'code_verifier': verifier})
        if 'access_token' not in b: raise ApiError(f'TikTok login failed: {b}')
        _, _, u = req('GET', 'https://open.tiktokapis.com/v2/user/info/?fields=open_id,display_name,username', headers={'Authorization': 'Bearer ' + b['access_token']})
        info = u.get('data', {}).get('user', {})
        change_channels(lambda chs: chs.update({'tt:' + b['open_id']: {
            'type': 'tiktok', 'name': info.get('display_name', 'TikTok'), 'username': info.get('username', ''),
            'access_token': b['access_token'], 'refresh_token': b['refresh_token'], 'expires': time.time() + b['expires_in']}}))


# ---------- web ----------
def public_state():
    posts, err, settings = [], '', {}
    if (TOK.get('drive') or {}).get('posts_file'):
        try:
            load_channels(); db = read_json(TOK['drive']['posts_file'], {'posts': []})
            posts, settings = db['posts'], db.get('settings', {})
        except Exception as e: err = f'Could not reach Google Drive: {e}'[:300]
    return {
        'config': {'google': bool(CFG.get('google_client_id')), 'meta': bool(CFG.get('meta_app_id')), 'tiktok': bool(CFG.get('tiktok_client_key'))},
        'drive': {'email': TOK['drive'].get('email', '')} if TOK.get('drive') else None,
        'online': ONLINE, 'error': err, 'trash_after_24h': settings.get('trash_after_24h', True),
        'channels': [{'key': k, 'type': c['type'], 'name': c['name']} for k, c in TOK['channels'].items()],
        'posts': sorted(posts, key=lambda p: p['at'], reverse=True),
    }

class H(http.server.BaseHTTPRequestHandler):
    def send(s, code, body=b'', ctype='application/json', extra=None):
        if isinstance(body, (dict, list)): body = json.dumps(body).encode()
        elif isinstance(body, str): body = body.encode()
        s.send_response(code); s.send_header('Content-Type', ctype); s.send_header('Cache-Control', 'no-store')
        for k, v in (extra or {}).items(): s.send_header(k, v)
        s.end_headers(); s.wfile.write(body)

    def do_GET(s):
        path, _, qs = s.path.partition('?'); q = dict(urllib.parse.parse_qsl(qs))
        try:
            if path == '/':
                return s.send(200, open(os.path.join(D, 'index.html'), 'rb').read(), 'text/html; charset=utf-8')
            if path == '/api/state':
                with lock: return s.send(200, public_state())
            if path == '/api/storage':
                if not (TOK.get('drive') or {}).get('media_folder'): return s.send(200, {})
                return s.send(200, storage(q.get('fresh') == '1'))
            if path == '/api/config':
                return s.send(200, public_config())
            if path.startswith('/connect/'):
                return s.send(302, b'', extra={'Location': auth_url(path.split('/')[2])})
            if path.startswith('/oauth/'):
                oauth_callback(path.split('/')[2], q)
                return s.send(302, b'', extra={'Location': '/'})
            s.send(404, {'error': 'not found'})
        except Exception as e:
            traceback.print_exc()
            msg = str(e).replace('<', '&lt;')
            s.send(500, f'<p style="font:16px sans-serif;padding:2em">Something went wrong: {msg}</p><p style="font:16px sans-serif;padding:0 2em"><a href="/">Back</a></p>', 'text/html; charset=utf-8')

    def do_POST(s):
        if s.headers.get('Origin') not in ORIGINS: return s.send(403, {'error': 'forbidden'})
        try:
            parts = s.path.strip('/').split('/')
            if parts[:2] == ['api', 'media']:
                if not TOK.get('drive'): raise ApiError('Connect Google Drive first')
                size = int(s.headers['Content-Length'])
                if size <= 0: raise ApiError('That file is empty')
                name = urllib.parse.unquote(s.headers.get('X-Filename', 'video.mp4'))
                mime = s.headers.get('Content-Type') or 'video/mp4'
                return s.send(200, drive_upload_stream(name, mime, size, s.rfile.read))
            body = json.loads(s.rfile.read(int(s.headers.get('Content-Length', 0))) or b'{}')
            if parts == ['api', 'quit']:  # a newer copy started by start.bat takes over
                print('A newer Cuepost was started; this window can be closed.')
                threading.Thread(target=lambda: (time.sleep(0.5), os._exit(0)), daemon=True).start()
                return s.send(200, {'ok': True})
            if parts == ['api', 'settings']:
                if not (TOK.get('drive') or {}).get('posts_file'): raise ApiError('Connect Google Drive first')
                set_settings(body); return s.send(200, {'ok': True})
            if parts == ['api', 'config']:
                return s.send(200, {'msg': save_config(body)})
            if parts[:2] == ['api', 'posts'] and len(parts) == 2:
                return s.send(200, new_post(body))
            if parts[:2] == ['api', 'posts'] and len(parts) == 4:
                post_action(parts[2], parts[3], body)
                return s.send(200, {'ok': True})
            if parts[:2] == ['api', 'channels'] and parts[3:] == ['remove']:
                change_channels(lambda chs: chs.pop(urllib.parse.unquote(parts[2]), None))
                return s.send(200, {'ok': True})
            s.send(404, {'error': 'not found'})
        except Exception as e:
            traceback.print_exc(); s.send(400, {'error': str(e)[:800]})

    def log_message(s, *a): pass


# ---------- post actions, shared by the page and the Claude (MCP) tools ----------
def new_post(body):
    if not TOK.get('drive'): raise ApiError('Connect Google Drive first')
    m = body.get('media') or {}
    if not m.get('id') or not body.get('channels'): raise ApiError('Pick a video and at least one account')
    unknown = [k for k in body['channels'] if k not in TOK['channels']] if TOK['channels'] else []
    if unknown: raise ApiError(f'Unknown account(s): {", ".join(unknown)}')
    chans, extra = list(body['channels']), extras(body)
    caps = {k: str(v)[:2200] for k, v in (body.get('captions') or {}).items() if k in chans and str(v or '').strip()}
    times = {k: v for k, v in (body.get('times') or {}).items() if k in chans and v}
    groups = {}  # an account with its own time becomes its own post, so the scheduler stays one-time-per-post
    for k in chans: groups.setdefault(times.get(k) or body.get('at') or '', []).append(k)
    gid, made = uuid.uuid4().hex[:12], []
    for t, ks in groups.items():
        at = parse(t) if t else now()
        made.append({'id': uuid.uuid4().hex[:12], 'caption': body.get('caption', '')[:2200], 'yt_title': body.get('yt_title', '')[:100],
                     'media': {k: m[k] for k in ('id', 'name', 'size', 'mime')}, 'channels': ks, 'captions': {k: caps[k] for k in ks if k in caps},
                     **extra, **({'group': gid} if len(groups) > 1 else {}),
                     'at': iso(at), 'status': 'scheduled', 'results': {}, 'created': iso(now())})
    change_posts(lambda posts: posts.extend(made))
    if ONLINE and any(parse(p['at']) <= now() for p in made): kick_online()
    return made[0] if len(made) == 1 else {**made[0], 'group_posts': made}

def extras(c):
    """Facebook tags, cover frame (Instagram, TikTok) and thumbnail image (YouTube), checked."""
    out = {}
    if 'fb_tags' in c: out['fb_tags'] = str(c['fb_tags'] or '')[:500]
    if 'fb_title' in c: out['fb_title'] = str(c['fb_title'] or '').strip()[:255]
    if 'cover_ms' in c:
        if c['cover_ms'] in (None, ''): out['cover_ms'] = None
        else:
            try: out['cover_ms'] = max(0, int(float(c['cover_ms'])))
            except (TypeError, ValueError): raise ApiError('The cover frame must be a time in milliseconds')
    if 'thumb' in c:
        t = c['thumb'] or None
        if t and (not t.get('id') or not str(t.get('mime', '')).startswith('image/')): raise ApiError('The thumbnail must be an image')
        if t and int(t.get('size', 0)) > 2 * 1024 * 1024: raise ApiError('YouTube thumbnails must be 2 MB or smaller')
        out['thumb'] = {k: t[k] for k in ('id', 'name', 'size', 'mime')} if t else None
    return out

def post_action(pid, action, changes=None):
    """delete, retry (only the failed platforms) or edit (a post that has not started yet)."""
    def f(posts):
        p = next((x for x in posts if x['id'] == pid), None)
        if not p: raise ApiError('Post not found')
        if p['status'] == 'publishing': raise ApiError('This post is being published right now')
        if action == 'delete': posts.remove(p)
        elif action == 'retry':
            if p['status'] not in ('failed', 'partial'): raise ApiError('Only a failed or partly posted post can be retried')
            p['results'] = {k: v for k, v in p['results'].items() if v.get('ok')}
            p['status'], p['at'] = 'scheduled', iso(now())
        elif action == 'edit':
            if p['status'] != 'scheduled': raise ApiError('Only a post that has not gone out yet can be edited')
            c = changes or {}
            if 'caption' in c: p['caption'] = str(c['caption'])[:2200]
            if 'yt_title' in c: p['yt_title'] = str(c['yt_title'])[:100]
            if 'at' in c: p['at'] = iso(parse(c['at']) if c['at'] else now())
            if 'channels' in c:
                if not c['channels']: raise ApiError('A post needs at least one account')
                p['channels'] = list(c['channels'])
            if 'captions' in c:
                p['captions'] = {k: str(v)[:2200] for k, v in (c['captions'] or {}).items() if k in p['channels'] and str(v or '').strip()}
            p.update(extras(c))
        else: raise ApiError('Unknown action')
        return json.loads(json.dumps(p))
    p = change_posts(f)
    if action == 'delete': p['trashed_files'] = trash_unused(p)
    if ONLINE and action in ('retry', 'edit') and parse(p['at']) <= now(): kick_online()
    return p

def kick_online():
    """'Post now' with online posting on: start the GitHub job right away instead of waiting for the next scheduled check."""
    threading.Thread(target=lambda: github('workflow', 'run', 'post.yml'), daemon=True).start()


if __name__ == '__main__':
    if '--once' in sys.argv:
        if not (TOK.get('drive') and CFG.get('google_client_id')):
            raise SystemExit(print('Not set up yet: add the GitHub secrets from SETUP.md.'))
        drive_setup(); run_due(); raise SystemExit
    if '--push-secrets' in sys.argv:
        if not ONLINE: raise SystemExit('Add "github_repo" to config.json first (see SETUP.md).')
        if not TOK.get('drive'): raise SystemExit('Connect Google Drive in the app first.')
        raise SystemExit(print('Saved to GitHub:', ', '.join(push_secrets())))
    if not CFG.get('google_client_id'): print('First run: fill in the Setup screen that opens in your browser.')
    if TOK.get('drive'):
        try: drive_setup()
        except Exception as e: print('Drive not reachable right now:', e)
    http.server.ThreadingHTTPServer.allow_reuse_address = False  # on Windows, True lets a second copy bind the same port
    try: srv = http.server.ThreadingHTTPServer(('127.0.0.1', PORT), H)
    except OSError:  # an older Cuepost is still open: ask it to step aside, so start.bat always runs the newest code
        try:
            other = json.loads(urllib.request.urlopen(BASE + '/api/state', timeout=30).read())
            if other.get('drive') and not TOK.get('drive'):  # never let a copy without your logins push out one that has them
                print(f'A Cuepost with your Google Drive is already running from another folder. Opening it; this folder ({D}) has no logins.')
                raise RuntimeError
            urllib.request.urlopen(urllib.request.Request(BASE + '/api/quit', b'{}', {'Origin': BASE, 'Content-Type': 'application/json'}), timeout=5)
            time.sleep(2); srv = http.server.ThreadingHTTPServer(('127.0.0.1', PORT), H)
            print('Closed the Cuepost that was already open and started this one.')
        except Exception:
            webbrowser.open(BASE); raise SystemExit('Cuepost is already running in another window. Close that window, then run start.bat again.')
    threading.Thread(target=scheduler, daemon=True).start()  # it stands aside while online posting is on
    print(f'Cuepost running at {BASE}  (close this window to stop it)')
    print('Posting runs online on GitHub; this window is only needed to add posts.' if ONLINE else 'Posts go out while this window is open.')
    webbrowser.open(BASE)
    srv.serve_forever()
