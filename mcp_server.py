# Cuepost for Claude: an MCP server over stdio, so an AI model can run Cuepost.
#   claude mcp add cuepost -- python "<this folder>/mcp_server.py"
# Same data as the app (your Google Drive); logins and keys never appear in tool output.
import json, mimetypes, os, sys, threading, traceback

OUT = sys.stdout
sys.stdout = sys.stderr  # the app prints progress; stdout carries only protocol messages
import app  # noqa: E402

NAME = {'youtube': 'YouTube', 'instagram': 'Instagram', 'facebook': 'Facebook', 'tiktok': 'TikTok'}
_ready = False

def ready():
    """Drive must be connected once in the app (it needs a browser sign-in); after that Claude can do the rest."""
    global _ready
    if not app.TOK.get('drive'): raise app.ApiError('Google Drive is not connected yet. Open Cuepost (start.bat), go to Setup and connect it.')
    if not _ready: app.drive_setup(); _ready = True
    app.load_channels()

def accounts():
    return [{'id': k, 'platform': NAME[c['type']], 'name': c['name']} for k, c in app.TOK['channels'].items()]

def resolve(names):
    """Accept account ids (ig:123), names (@sanky) or platforms (instagram)."""
    out = []
    for n in names or []:
        n0 = str(n).strip().lower()
        hits = [k for k, c in app.TOK['channels'].items() if n0 in (k.lower(), c['name'].lower(), c['name'].lower().lstrip('@'), c['type'])]
        if not hits: raise app.ApiError(f'No connected account matches "{n}". Connected: ' + ', '.join(f"{a['name']} ({a['platform']})" for a in accounts()))
        out += [h for h in hits if h not in out]
    return out

def view(p):
    if p.get('group_posts'): return {'posts': [view(x) for x in p['group_posts']], 'note': 'Accounts with their own time were saved as separate posts.'}
    names = {k: c['name'] + ' (' + NAME[c['type']] + ')' for k, c in app.TOK['channels'].items()}
    out = {'id': p['id'], 'status': p['status'], 'when_utc': p['at'], 'caption': p['caption'], 'youtube_title': p.get('yt_title', ''),
           'video': p['media']['name'], 'accounts': [names.get(k, k) for k in p['channels']],
           'results': {names.get(k, k): r for k, r in p['results'].items()}}
    if p.get('captions'): out['captions'] = {names.get(k, k): v for k, v in p['captions'].items()}
    if p.get('fb_tags'): out['facebook_tags'] = p['fb_tags']
    if p.get('fb_title'): out['facebook_title'] = p['fb_title']
    if p.get('cover_ms') is not None: out['cover_frame_seconds'] = p['cover_ms'] / 1000
    if p.get('thumb'): out['cover_image'] = p['thumb']['name']
    return out

def per_account(d, what):
    """{account name or id: value} to {account key: value}; one name may not match several accounts."""
    out = {}
    for n, v in (d or {}).items():
        ks = resolve([n])
        if len(ks) > 1: raise app.ApiError(f'"{n}" matches several accounts; use one account name or id for {what}')
        out[ks[0]] = v
    return out

def options(a):
    """Facebook tags, cover frame and YouTube thumbnail, as the app expects them."""
    o = {}
    if 'facebook_tags' in a: o['fb_tags'] = a['facebook_tags']
    if 'facebook_title' in a: o['fb_title'] = a['facebook_title']
    if 'cover_frame_seconds' in a: o['cover_ms'] = None if a['cover_frame_seconds'] is None else float(a['cover_frame_seconds']) * 1000
    path = a.get('thumbnail_path') or a.get('youtube_thumbnail_path')  # the old name still works
    if path: o['thumb'] = upload(path)
    return o

def upload(path):
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(path): raise app.ApiError(f'No file at {path}')
    size = os.path.getsize(path)
    if not size: raise app.ApiError('That file is empty')
    with open(path, 'rb') as f:
        return app.drive_upload_stream(os.path.basename(path), mimetypes.guess_type(path)[0] or 'video/mp4', size, f.read)

def go_now():
    """Online posting: start the GitHub job. Otherwise post from here, in the background."""
    if app.ONLINE: return 'GitHub is posting it now; check list_posts in a few minutes.'  # new_post / retry already started the job
    threading.Thread(target=app.run_due, daemon=True).start()
    return 'Posting now from this PC; check list_posts in a minute or two.'

# ---------- tools ----------
def t_status(a):
    c = app.CFG
    st = {'google_keys': bool(c.get('google_client_id') and c.get('google_client_secret')), 'meta_keys': bool(c.get('meta_app_id') and c.get('meta_app_secret')),
          'tiktok_keys': bool(c.get('tiktok_client_key') and c.get('tiktok_client_secret')), 'posts_with_pc_off': app.ONLINE,
          'google_drive': (app.TOK.get('drive') or {}).get('email') or bool(app.TOK.get('drive'))}
    if app.TOK.get('drive'):
        ready(); st['accounts'] = accounts()
        try:
            d = app.storage(); g = lambda n: f'{n / 2 ** 30:.2f} GB'
            st['google_drive_storage'] = {'used': g(d['used']), 'total': g(d['limit']) if d['limit'] else 'unlimited', 'percent_used': d['percent'],
                                          'cuepost_videos': g(d['cuepost']), 'in_trash': g(d['trash'])}
        except Exception as e: st['google_drive_storage'] = f'Could not read it: {e}'[:200]
    st['to_finish_setup'] = 'Open Cuepost (start.bat) and use the Setup tab: keys and sign-ins need a browser.'
    return st

def t_accounts(a): ready(); return accounts()

def t_connect_link(a):
    kind = {'google drive': 'drive', 'drive': 'drive', 'youtube': 'youtube', 'instagram': 'meta', 'facebook': 'meta', 'meta': 'meta', 'tiktok': 'tiktok'}.get(str(a.get('platform', '')).lower())
    if not kind: raise app.ApiError('platform must be one of: google drive, youtube, instagram, facebook, tiktok')
    return {'open_in_browser': f'{app.BASE}/connect/{kind}', 'note': 'Cuepost must be running (start.bat). The person signs in, then the account appears in list_accounts.'}

def t_upload(a): ready(); return {'video': upload(a['path']), 'next': 'Pass this video to create_post.'}

def t_create(a):
    ready()
    media = a.get('video') or (upload(a['video_path']) if a.get('video_path') else None)
    if not media: raise app.ApiError('Give video_path (a file on this PC) or video (from upload_video)')
    p = app.new_post({'media': media, 'caption': a.get('caption', ''), 'yt_title': a.get('youtube_title', ''),
                      'channels': resolve(a.get('accounts')), 'at': a.get('when'), 'captions': per_account(a.get('captions'), 'captions'),
                      'times': per_account(a.get('times'), 'times'), **options(a)})
    out = view(p)
    if p.get('group_posts'):
        if any(app.parse(x['at']) <= app.now() for x in p['group_posts']): go_now()
        return out
    if not a.get('when'): out['note'] = go_now()
    elif app.ONLINE: out['note'] = 'Scheduled. GitHub checks every 5 minutes, so it goes out within about 5 to 15 minutes of this time, even with the PC off.'
    else: out['note'] = 'Scheduled. Cuepost must be open on this PC at that time, or turn on posting with the PC off in Setup.'
    return out

def t_list(a):
    ready()
    f = a.get('filter', 'all')
    keep = {'upcoming': ('scheduled', 'publishing'), 'posted': ('done',), 'attention': ('failed', 'partial')}.get(f)
    posts = [p for p in app.read_posts() if not keep or p['status'] in keep]
    return [view(p) for p in sorted(posts, key=lambda p: p['at'], reverse=f != 'upcoming')][:int(a.get('limit', 50))]

def t_edit(a):
    ready()
    ch = {k2: a[k] for k, k2 in (('caption', 'caption'), ('youtube_title', 'yt_title'), ('when', 'at')) if k in a}
    if 'accounts' in a: ch['channels'] = resolve(a['accounts'])
    if 'captions' in a: ch['captions'] = per_account(a['captions'], 'captions')
    ch.update(options(a))
    return view(app.post_action(a['id'], 'edit', ch))

def t_cancel(a):
    ready(); p = app.post_action(a['id'], 'delete')
    return {'ok': True, 'note': 'Removed from the queue. ' + ('Its video went to the Google Drive trash (restorable for 30 days).' if p['trashed_files'] or p.get('trashed') else 'The video stays in Google Drive because another post uses it.')}

def t_retry(a):
    ready(); p = app.post_action(a['id'], 'retry')
    return {**view(p), 'note': go_now()}

S = {'type': 'string'}
ACCTS = {'type': 'array', 'items': S, 'description': 'Account ids, names (e.g. @sanky) or platforms (instagram, facebook, tiktok, youtube). See list_accounts.'}
WHEN = {'type': 'string', 'description': 'ISO 8601 time with a timezone, e.g. 2026-12-24T18:30:00+05:30. Leave out to post now.'}
CAPS = {'type': 'object', 'description': 'Optional: a different caption for some accounts, {account: caption}. Others use caption.'}
EXTRA = {'facebook_title': {**S, 'description': 'Title of the Facebook reel, up to 255 characters'},
         'facebook_tags': {**S, 'description': 'Hashtags added to the end of the Facebook caption only, e.g. "#science #space"'},
         'cover_frame_seconds': {'type': 'number', 'description': 'Second of the video to use as the Instagram cover when there is no cover image (TikTok covers are picked when posting the draft)'},
         'thumbnail_path': {**S, 'description': 'A JPG on this PC, up to 2 MB, used as the cover image on YouTube (needs a phone-verified channel), Instagram and Facebook'}}
TOOLS = [
    ('cuepost_status', 'What is set up in Cuepost: keys, Google Drive, connected accounts, whether posts go out with the PC off.', {}, [], t_status),
    ('list_accounts', 'List the connected social accounts you can post to.', {}, [], t_accounts),
    ('connect_account_link', 'Get the link the person opens to connect an account (needs a browser sign-in).', {'platform': {**S, 'description': 'google drive, youtube, instagram, facebook or tiktok'}}, ['platform'], t_connect_link),
    ('upload_video', 'Upload a video file from this PC into the Cuepost folder in Google Drive.', {'path': {**S, 'description': 'Full path to the video file'}}, ['path'], t_upload),
    ('create_post', 'Post or schedule a video to one or more accounts. Give video_path, or video from upload_video.',
     {'video_path': S, 'video': {'type': 'object', 'description': 'The video object upload_video returned'}, 'caption': {**S, 'description': 'Up to 2,200 characters, hashtags included'},
      'accounts': ACCTS, 'when': WHEN, 'youtube_title': {**S, 'description': 'Up to 100 characters; defaults to the caption first line'},
      'captions': CAPS, 'times': {'type': 'object', 'description': 'Optional: a different time for some accounts, {account: ISO time}. Each distinct time becomes its own post.'}, **EXTRA},
     ['accounts'], t_create),
    ('list_posts', 'List posts and how each platform went.', {'filter': {'type': 'string', 'enum': ['all', 'upcoming', 'posted', 'attention']}, 'limit': {'type': 'integer'}}, [], t_list),
    ('edit_post', 'Change a post that has not gone out yet: caption(s), time, accounts, YouTube title, Facebook tags, cover frame or thumbnail.',
     {'id': S, 'caption': S, 'when': WHEN, 'accounts': ACCTS, 'youtube_title': S, 'captions': CAPS, **EXTRA}, ['id'], t_edit),
    ('cancel_post', 'Remove a post from the queue. Its video goes to the Google Drive trash unless another post uses it.', {'id': S}, ['id'], t_cancel),
    ('retry_post', 'Retry a failed or partly posted post, only on the platforms that failed.', {'id': S}, ['id'], t_retry),
]
BY_NAME = {t[0]: t for t in TOOLS}

def handle(msg):
    m, mid = msg.get('method'), msg.get('id')
    if m == 'initialize':
        return {'protocolVersion': msg.get('params', {}).get('protocolVersion', '2025-06-18'), 'capabilities': {'tools': {}},
                'serverInfo': {'name': 'cuepost', 'version': '1.0.0'},
                'instructions': 'Cuepost posts videos to Instagram, Facebook and YouTube from Google Drive. TikTok videos arrive in the TikTok inbox as drafts the person posts with one tap. Start with cuepost_status. Times are ISO 8601 with a timezone.'}
    if m == 'ping': return {}
    if m == 'tools/list':
        return {'tools': [{'name': n, 'description': d, 'inputSchema': {'type': 'object', 'properties': p, 'required': r}} for n, d, p, r, _ in TOOLS]}
    if m == 'tools/call':
        name, args = msg['params']['name'], msg['params'].get('arguments') or {}
        if name not in BY_NAME: raise KeyError(f'Unknown tool {name}')
        try: return {'content': [{'type': 'text', 'text': json.dumps(BY_NAME[name][4](args), indent=1)}], 'isError': False}
        except Exception as e:
            traceback.print_exc()
            return {'content': [{'type': 'text', 'text': str(e)[:1500]}], 'isError': True}
    if mid is None: return None  # a notification
    raise KeyError(f'Unknown method {m}')

def main():
    for line in sys.stdin:
        if not line.strip(): continue
        try: msg = json.loads(line)
        except ValueError: continue
        try: res, err = handle(msg), None
        except Exception as e: res, err = None, {'code': -32601, 'message': str(e)}
        if msg.get('id') is None: continue
        OUT.write(json.dumps({'jsonrpc': '2.0', 'id': msg['id'], **({'error': err} if err else {'result': res})}) + '\n'); OUT.flush()

if __name__ == '__main__':
    main()
