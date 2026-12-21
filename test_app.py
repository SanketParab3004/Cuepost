# Offline self-check: python test_app.py  (no network, no real accounts)
import io, json, os, subprocess, sys, threading, urllib.request, urllib.error
from datetime import timedelta
import app
import tempfile as _t; _tmp = _t.mkdtemp(); app.CFG_FILE, app.TOK_FILE = _tmp + '/config.json', _tmp + '/tokens.json'  # never write the real logins

MB = 1024 * 1024

# TikTok chunk plan
assert app.tiktok_chunks(3 * MB) == (3 * MB, 1)
assert app.tiktok_chunks(64 * MB) == (64 * MB, 1)
assert app.tiktok_chunks(95 * MB) == (10 * MB, 9)  # last chunk carries 15 MB

# scheduling and crash recovery: only a stale claim is given up, a running one is left alone
t = app.now()
posts = [{'id': 'a', 'status': 'scheduled', 'at': app.iso(t - timedelta(minutes=1))},
         {'id': 'b', 'status': 'scheduled', 'at': app.iso(t + timedelta(hours=1))},
         {'id': 'c', 'status': 'done', 'at': app.iso(t - timedelta(days=1))}]
assert [p['id'] for p in app.due(posts, t)] == ['a']
busy = [{'status': 'publishing', 'at': app.iso(t), 'claimed': app.iso(t - timedelta(minutes=5)), 'channels': ['x'], 'results': {}},
        {'status': 'publishing', 'at': app.iso(t), 'claimed': app.iso(t - timedelta(hours=2)), 'channels': ['x', 'y'], 'results': {'x': {'ok': True}}}]
app.recover(busy, t)
assert busy[0]['status'] == 'publishing' and busy[1]['status'] == 'partial' and busy[1]['results']['y']['ok'] is False

# Drive resumable upload: chunk ranges and the 308 handshake
calls = []
def fake_req(method, url, data=None, headers=None, **kw):
    calls.append((method, headers))
    if method == 'POST': return 200, {'Location': 'https://up/session'}, {}
    end = int(headers['Content-Range'].split('-')[1].split('/')[0]); total = int(headers['Content-Range'].split('/')[1])
    return (200, {}, {'id': 'F1', 'name': 'v.mp4', 'size': str(total)}) if end == total - 1 else (308, {}, {})
app.req, app.gauth = fake_req, lambda: {}
app.TOK['drive'] = {'media_folder': 'M', 'posts_file': 'P', 'channels_file': 'C', 'refresh_token': 'R'}
size = 20 * MB + 5
r = app.drive_upload_stream('v.mp4', 'video/mp4', size, io.BytesIO(b'x' * size).read)
assert r == {'id': 'F1', 'name': 'v.mp4', 'size': size, 'mime': 'video/mp4'}, r
assert [h['Content-Range'] for m, h in calls if m == 'PUT'] == [f'bytes 0-{8*MB-1}/{size}', f'bytes {8*MB}-{16*MB-1}/{size}', f'bytes {16*MB}-{size-1}/{size}']

# Instagram: resumable container -> upload -> poll -> publish
seq = []
def ig_req(method, url, data=None, headers=None, form=None, **kw):
    seq.append(url.split('?')[0].split('/v25.0/')[-1])
    if url.endswith('/media') and method == 'POST': return 200, {}, {'id': 'C1'}
    if 'rupload' in url: assert headers['file_size'] == '10' and headers['Authorization'] == 'OAuth T'; return 200, {}, {'success': True}
    if 'status_code' in url: return 200, {}, {'status_code': 'FINISHED'}
    if 'media_publish' in url: return 200, {}, {'id': 'M1'}
    return 200, {}, {'permalink': 'https://instagram.com/reel/x'}
app.req, app.drive_open = ig_req, lambda fid: io.BytesIO(b'0123456789')
post = {'caption': 'hi', 'media': {'id': 'F1', 'name': 'v.mp4', 'size': 10, 'mime': 'video/mp4'}}
assert app.publish_instagram({'id': 'IG', 'token': 'T'}, post) == 'https://instagram.com/reel/x'
assert seq == ['IG/media', 'C1', 'C1', 'IG/media_publish', 'M1'], seq
forms = []
app.req = lambda method, url, form=None, **kw: (forms.append(form), ig_req(method, url, form=form, **kw))[1]
app.publish_instagram({'id': 'IG', 'token': 'T', 'key': 'ig:1', 'type': 'instagram'}, {**post, 'captions': {'ig:1': 'own'}, 'cover_ms': 2000})
assert forms[0]['caption'] == 'own' and forms[0]['thumb_offset'] == '2000', forms[0]
# Instagram cover image: parked as a hidden Page photo, its address sent as cover_url, then the photo removed
calls = []
def ig_cover(method, url, form=None, data=None, headers=None, **kw):
    calls.append((method, url.split('?')[0].split('/v25.0/')[-1])); forms.append(form)
    if url.split('?')[0].endswith('/me'): return 200, {}, {'id': 'PAGE'}
    if url.split('?')[0].endswith('/photos'): assert b'name="temporary"' in data and b'IMG' in data; return 200, {}, {'id': 'PH'}
    if 'fields=images' in url: return 200, {}, {'images': [{'width': 100, 'source': 'https://small'}, {'width': 1080, 'source': 'https://big'}]}
    return ig_req(method, url, data=data, headers=headers, form=form, **kw)
app.req, app.drive_open = ig_cover, lambda fid: io.BytesIO(b'IMG' if fid == 'T1' else b'0123456789')
forms.clear()
thumb = {'id': 'T1', 'name': 'c.jpg', 'size': 3, 'mime': 'image/jpeg'}
assert app.publish_instagram({'id': 'IG', 'token': 'T', 'key': 'ig:1', 'type': 'instagram'}, {**post, 'thumb': thumb, 'cover_ms': 500}) == 'https://instagram.com/reel/x'
container = next(f for f in forms if f and f.get('media_type') == 'REELS')
assert container['cover_url'] == 'https://big' and 'thumb_offset' not in container and ('DELETE', 'PH') in calls, calls
# Facebook cover image goes to the reel's thumbnails edge
forms.clear(); thumbs = []
def fb_req(method, url, form=None, data=None, headers=None, **kw):
    forms.append(form)
    if '/thumbnails' in url: thumbs.append(data); return 200, {}, {'success': True}
    return 200, {}, {'video_id': 'V9'}
app.req = fb_req
assert app.publish_facebook({'id': 'PG', 'token': 'T', 'key': 'fb:1', 'type': 'facebook'}, {**post, 'thumb': thumb}) == 'https://www.facebook.com/reel/V9'
assert len(thumbs) == 1 and b'name="is_preferred"' in thumbs[0] and b'IMG' in thumbs[0]
app.drive_open = lambda fid: io.BytesIO(b'0123456789')
forms.clear()
app.req = lambda method, url, form=None, **kw: (forms.append(form), (200, {}, {'video_id': 'V9'}))[1]
app.publish_facebook({'id': 'PG', 'token': 'T', 'key': 'fb:1', 'type': 'facebook'}, {**post, 'fb_title': 'My title', 'fb_tags': 'a'})
assert forms[-1]['title'] == 'My title' and forms[-1]['description'] == 'hi\n\n#a', forms[-1]

# Fake Drive for the post list and logins
DRIVE = {'P': {'posts': []}, 'C': {'channels': {'ig:1': {'type': 'instagram', 'name': '@me', 'token': 'SECRET'},
                                                'yt:1': {'type': 'youtube', 'name': 'Me', 'refresh_token': 'SECRET'}}}}
app.read_json = lambda fid, default: json.loads(json.dumps(DRIVE.get(fid, default)))
app.write_json = lambda fid, data: DRIVE.__setitem__(fid, json.loads(json.dumps(data)))
def add_post(pid, minutes_ago=1, channels=('ig:1', 'yt:1')):
    DRIVE['P']['posts'].append({'id': pid, 'caption': '', 'channels': list(channels), 'results': {}, 'status': 'scheduled',
                                'at': app.iso(app.now() - timedelta(minutes=minutes_ago)), 'media': post['media']})
stored = lambda pid: next(p for p in DRIVE['P']['posts'] if p['id'] == pid)

# run_due: one platform fails, one works -> partial; a post added meanwhile survives; a second run does not repost
hits = []
def yt_fail(ch, p):
    hits.append('yt'); add_post('late', minutes_ago=-60)  # the PC adds a post while the online poster is busy
    raise app.ApiError('quota')
app.PUBLISH = {'instagram': lambda ch, p: hits.append('ig') or 'https://ig', 'youtube': yt_fail}
add_post('p1')
app.run_due()
assert stored('p1')['status'] == 'partial' and stored('p1')['results']['yt:1']['msg'] == 'quota', stored('p1')
assert stored('late')['status'] == 'scheduled'
app.run_due()
assert hits == ['ig', 'yt'], hits
# retry only re-sends the failed platform
app.PUBLISH['youtube'] = lambda ch, p: hits.append('yt') or 'https://yt'
p = stored('p1'); p['results'] = {k: v for k, v in p['results'].items() if v['ok']}; p['status'] = 'scheduled'
app.run_due()
assert stored('p1')['status'] == 'done' and hits == ['ig', 'yt', 'yt'], hits

# TikTok: the video goes to the inbox as a draft (no caption on TikTok's side; Cuepost keeps it to copy)
tt = []
def tt_req(method, url, js=None, headers=None, data=None, **kw):
    tt.append(url.split('/v2/')[-1])
    if 'inbox/video/init' in url: assert 'post_info' not in js; return 200, {}, {'data': {'publish_id': 'P1', 'upload_url': 'https://up'}}
    if 'status/fetch' in url: return 200, {}, {'data': {'status': 'SEND_TO_USER_INBOX'}}
    return 200, {}, {}
real_tok, real_open = app.tiktok_token, app.drive_open
app.req, app.drive_open, app.tiktok_token = tt_req, lambda fid: io.BytesIO(b'0123456789'), lambda ch: 'A'
r = app.publish_tiktok({'username': 'me', 'type': 'tiktok', 'key': 'tt:1'}, post)
assert tt == ['post/publish/inbox/video/init/', 'https://up', 'post/publish/status/fetch/'] and 'Draft sent' in r[1], (tt, r)
app.tiktok_token, app.drive_open = real_tok, real_open
# TikTok token refresh is written back to Drive at once (TikTok can rotate refresh tokens)
DRIVE['C']['channels']['tt:1'] = {'type': 'tiktok', 'name': 'T', 'refresh_token': 'old', 'expires': 0}
app.CFG.update(tiktok_client_key='k', tiktok_client_secret='s')
app.req = lambda *a, **k: (200, {}, {'access_token': 'A2', 'refresh_token': 'new', 'expires_in': 86400})
app.load_channels()
assert app.tiktok_token(app.TOK['channels']['tt:1']) == 'A2' and DRIVE['C']['channels']['tt:1']['refresh_token'] == 'new'

# HTTP API: create a post, refuse foreign origins, never leak tokens
DRIVE['P']['posts'] = []
srv = app.http.server.ThreadingHTTPServer(('127.0.0.1', 0), app.H); port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
def post_json(path, body, origin=app.BASE):
    r = urllib.request.Request(f'http://127.0.0.1:{port}{path}', json.dumps(body).encode(), {'Content-Type': 'application/json', 'Origin': origin})
    try: return urllib.request.urlopen(r).status
    except urllib.error.HTTPError as e: return e.code
m = post['media']
assert post_json('/api/posts', {'media': m, 'channels': ['ig:1']}, origin='http://evil.example') == 403
assert post_json('/api/posts', {'media': m, 'channels': []}) == 400
assert post_json('/api/posts', {'media': m, 'channels': ['ig:1'], 'caption': 'x', 'at': '2030-01-01T10:00:00.000Z'}) == 200
assert DRIVE['P']['posts'][0]['at'] == '2030-01-01T10:00:00Z' and DRIVE['P']['posts'][0]['status'] == 'scheduled'
st = json.loads(urllib.request.urlopen(f'http://127.0.0.1:{port}/api/state').read())
assert len(st['posts']) == 1 and 'SECRET' not in json.dumps(st)
pid = DRIVE['P']['posts'][0]['id']  # the page's Edit Post window
assert post_json(f'/api/posts/{pid}/edit', {'caption': 'new', 'channels': ['ig:1'], 'at': '2030-01-02T10:00:00.000Z'}) == 200
assert DRIVE['P']['posts'][0]['caption'] == 'new' and DRIVE['P']['posts'][0]['at'] == '2030-01-02T10:00:00Z'
assert post_json(f'/api/posts/{pid}/edit', {'channels': []}) == 400
# separate captions, separate times, Facebook tags, cover frame and thumbnail
DRIVE['P']['posts'] = []
DRIVE['C']['channels']['fb:1'] = {'type': 'facebook', 'name': 'Page', 'token': 'SECRET'}
app.load_channels()
body = {'media': m, 'channels': ['ig:1', 'yt:1', 'fb:1'], 'caption': 'main', 'at': '2030-01-01T10:00:00.000Z',
        'captions': {'ig:1': 'for insta', 'yt:1': '  '}, 'times': {'fb:1': '2030-01-01T12:00:00.000Z'},
        'fb_tags': 'science, #space', 'cover_ms': 1500, 'thumb': {'id': 'T1', 'name': 't.jpg', 'size': 1000, 'mime': 'image/jpeg'}}
assert post_json('/api/posts', body) == 200
two = sorted(DRIVE['P']['posts'], key=lambda p: p['at'])
assert [p['channels'] for p in two] == [['ig:1', 'yt:1'], ['fb:1']] and two[1]['at'] == '2030-01-01T12:00:00Z'
assert two[0]['group'] == two[1]['group'] and two[0]['captions'] == {'ig:1': 'for insta'} and two[1]['captions'] == {}
chs = app.TOK['channels']
assert app.caption(two[0], chs['ig:1']) == 'for insta' and app.caption(two[0], chs['yt:1']) == 'main'
assert app.caption(two[1], chs['fb:1']) == 'main\n\n#science #space' and two[0]['cover_ms'] == 1500 and two[0]['thumb']['id'] == 'T1'
assert post_json('/api/posts', {**body, 'thumb': {'id': 'x', 'name': 'a.mp4', 'size': 1, 'mime': 'video/mp4'}}) == 400
assert post_json('/api/posts', {**body, 'cover_ms': 'soon'}) == 400
pid = two[1]['id']
assert post_json(f'/api/posts/{pid}/edit', {'captions': {'fb:1': 'fb only'}, 'fb_tags': '', 'cover_ms': None, 'thumb': None}) == 200
e = stored(pid)
assert app.caption(e, chs['fb:1']) == 'fb only' and e['cover_ms'] is None and e['thumb'] is None
# 24 hours after a post went out everywhere, its video and thumbnail go to Drive trash; files other posts need stay
old, new = app.iso(app.now() - timedelta(hours=25)), app.iso(app.now() - timedelta(hours=1))
mk = lambda i, st, done, vid, th=None: {'id': i, 'status': st, 'at': done, 'done_at': done, 'channels': [], 'results': {}, 'caption': '',
                                        'media': {'id': vid, 'name': 'v', 'size': 1, 'mime': 'video/mp4'}, **({'thumb': {'id': th}} if th else {})}
DRIVE['P'] = {'posts': [mk('o1', 'done', old, 'V1', 'T1'), mk('o2', 'done', old, 'V2'), mk('s2', 'scheduled', new, 'V2'),
                        mk('n3', 'done', new, 'V3'), mk('f4', 'failed', old, 'V4')]}
patched = []
app.req = lambda method, url, **kw: (patched.append((method, url.rsplit('/', 1)[1], kw.get('js'))), (200, {}, {}))[1]
assert app.trash_posted() == ['V1', 'T1'] and all(m == 'PATCH' and js == {'trashed': True} for m, _, js in patched), patched
assert stored('o1')['trashed'] and 'trashed' not in stored('o2') and 'trashed' not in stored('n3') and 'trashed' not in stored('f4')
assert app.trash_posted() == []  # already done; o2 still waits for s2
assert post_json('/api/settings', {'trash_after_24h': False}) == 200 and DRIVE['P']['settings'] == {'trash_after_24h': False}
DRIVE['P']['posts'].append(mk('o5', 'done', old, 'V5'))
assert app.trash_posted() == [] and json.loads(urllib.request.urlopen(f'http://127.0.0.1:{port}/api/state').read())['trash_after_24h'] is False
# deleting a post trashes its video and thumbnail, unless another post still uses them
DRIVE['P'] = {'posts': [mk('d1', 'scheduled', new, 'W1', 'U1'), mk('d2', 'scheduled', new, 'W2'), mk('d3', 'scheduled', new, 'W2')]}
patched.clear()
assert post_json('/api/posts/d1/delete', {}) == 200 and [u for _, u, _ in patched] == ['W1', 'U1'], patched
patched.clear()
assert post_json('/api/posts/d2/delete', {}) == 200 and patched == []
# Drive storage: quota from the About API, Cuepost's own share from its media folder (two pages)
pages = iter([{'files': [{'size': '100'}, {'size': '50'}], 'nextPageToken': 'n'}, {'files': [{'size': '25'}]}])
app.req = lambda method, url, **kw: (200, {}, {'storageQuota': {'limit': '1000', 'usage': '950', 'usageInDriveTrash': '300'}} if '/about' in url else next(pages))
st = json.loads(urllib.request.urlopen(f'http://127.0.0.1:{port}/api/storage?fresh=1').read())
assert st == {'used': 950, 'limit': 1000, 'trash': 300, 'cuepost': 175, 'percent': 95.0}, st
srv.shutdown()

# Setup screen: secrets saved but never sent back; blank secret keeps the old one; bad repo refused
import tempfile
app.CFG_FILE = os.path.join(tempfile.mkdtemp(), 'config.json'); app.CFG.clear(); app.TOK['drive'] = None
assert app.public_state()['drive'] is None  # first run, nothing connected yet
assert app.save_config({'google_client_id': ' id1 ', 'google_client_secret': 'S1', 'github_repo': ''}) == 'Keys saved.'
assert app.save_config({'google_client_id': 'id1', 'google_client_secret': ''}) and app.CFG['google_client_secret'] == 'S1'
assert app.load(app.CFG_FILE, {})['google_client_id'] == 'id1' and not app.ONLINE
pc = app.public_config()
assert 'S1' not in json.dumps(pc) and pc['google_client_secret_set'] is True and pc['redirects']['tiktok'].endswith('/oauth/tiktok')
try: app.save_config({'github_repo': 'not a repo'}); raise AssertionError('bad repo accepted')
except app.ApiError: pass
assert 'when you connect Google Drive' in app.save_config({'github_repo': 'me/Cuepost'}) and app.ONLINE

# The online job exits cleanly when it has not been set up yet
env = {k: v for k, v in os.environ.items() if not k.startswith(('GOOGLE_', 'TIKTOK_'))}
env['GITHUB_ACTIONS'] = 'true'
bare = tempfile.mkdtemp()  # a fresh folder with no config.json or tokens.json, like the GitHub runner
import shutil; shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'app.py'), bare)
r = subprocess.run([sys.executable, 'app.py', '--once'], cwd=bare, env=env, capture_output=True, text=True)
assert r.returncode == 0 and 'Not set up yet' in r.stdout, (r.returncode, r.stdout, r.stderr)
print('all checks passed')
