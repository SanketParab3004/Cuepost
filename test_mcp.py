# Offline check of the Claude (MCP) tools: python test_mcp.py  (no network, no real accounts)
import json, os, subprocess, sys, tempfile
D = os.path.dirname(os.path.abspath(__file__))

# 1. Over real stdio, the way Claude Desktop and Claude Code talk to it
env = {k: v for k, v in os.environ.items() if not k.startswith(('GOOGLE_', 'TIKTOK_'))}
p = subprocess.Popen([sys.executable, os.path.join(D, 'mcp_server.py')], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, cwd=tempfile.gettempdir())
def rpc(i, method, params=None):
    p.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': i, 'method': method, 'params': params or {}}) + '\n'); p.stdin.flush()
    return json.loads(p.stdout.readline())
init = rpc(1, 'initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}})
assert init['result']['serverInfo']['name'] == 'cuepost'
p.stdin.write(json.dumps({'jsonrpc': '2.0', 'method': 'notifications/initialized'}) + '\n'); p.stdin.flush()
names = [t['name'] for t in rpc(2, 'tools/list')['result']['tools']]
assert names == ['cuepost_status', 'list_accounts', 'connect_account_link', 'upload_video', 'create_post', 'list_posts', 'edit_post', 'cancel_post', 'retry_post'], names
r = rpc(3, 'tools/call', {'name': 'list_posts', 'arguments': {}})['result']
assert r['isError'] if not os.path.exists(os.path.join(D, 'tokens.json')) else True
assert 'error' in rpc(4, 'nope')
p.stdin.close(); p.wait(10)

# 2. In process, against a fake Drive
import mcp_server as m
app = m.app
import tempfile as _t; _tmp = _t.mkdtemp(); app.CFG_FILE, app.TOK_FILE = _tmp + '/config.json', _tmp + '/tokens.json'  # never write the real logins
DRIVE = {'P': {'posts': []}, 'C': {'channels': {'ig:1': {'type': 'instagram', 'id': '1', 'name': '@sanky', 'token': 'SECRET'},
                                                'yt:9': {'type': 'youtube', 'name': 'Sanky', 'refresh_token': 'SECRET'}}}}
app.TOK['drive'] = {'refresh_token': 'SECRET', 'posts_file': 'P', 'channels_file': 'C', 'media_folder': 'M', 'email': 'me@x.com'}
app.drive_setup = lambda: None
app.read_json = lambda fid, default: json.loads(json.dumps(DRIVE.get(fid, default)))
app.write_json = lambda fid, data: DRIVE.__setitem__(fid, json.loads(json.dumps(data)))
app.drive_upload_stream = lambda name, mime, size, read: {'id': 'F1', 'name': name, 'size': size, 'mime': mime}
app.ONLINE = True; kicked = []; app.kick_online = lambda: kicked.append(1)
call = lambda name, **a: json.loads(m.handle({'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': a}})['content'][0]['text'])
err = lambda name, **a: m.handle({'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': a}})

vid = os.path.join(tempfile.mkdtemp(), 'snow.mp4'); open(vid, 'wb').write(b'x' * 1000)
st = call('cuepost_status')
assert st['google_drive'] == 'me@x.com' and len(st['accounts']) == 2 and 'SECRET' not in json.dumps(st)
assert [a['id'] for a in call('list_accounts')] == ['ig:1', 'yt:9']
p1 = call('create_post', video_path=vid, caption='Why snow squeaks', accounts=['instagram', '@sanky', 'Sanky'], when='2030-01-01T18:30:00+05:30')
assert p1['status'] == 'scheduled' and p1['when_utc'] == '2030-01-01T13:00:00Z' and p1['video'] == 'snow.mp4' and len(p1['accounts']) == 2, p1
assert err('create_post', video_path=vid, accounts=['linkedin'])['isError']
assert app.parse('2030-01-01T18:30:00').tzinfo is not None  # no zone: read as local time, never crashes the scheduler
p2 = call('create_post', video=call('upload_video', path=vid)['video'], caption='now', accounts=['youtube'])
assert kicked == [1] and 'GitHub is posting' in p2['note']
e = call('edit_post', id=p1['id'], caption='New caption', accounts=['youtube'])
assert e['caption'] == 'New caption' and e['accounts'] == ['Sanky (YouTube)']
assert [x['id'] for x in call('list_posts', filter='upcoming')] == [p2['id'], p1['id']]
DRIVE['P']['posts'][0].update(status='failed', results={'ig:1': {'ok': False, 'msg': 'boom'}})
r = call('retry_post', id=DRIVE['P']['posts'][0]['id'])
assert r['status'] == 'scheduled' and r['results'] == {}
assert err('retry_post', id=p2['id'])['isError']  # nothing failed there
trashes = []; app.req = lambda method, url, **kw: (trashes.append(url.rsplit('/', 1)[1]), (200, {}, {}))[1]; app.gauth = lambda: {}
c = call('cancel_post', id=p1['id'])
assert c['ok'] and len(DRIVE['P']['posts']) == 1 and trashes == [] and 'another post uses it' in c['note'], c  # p2 still uses the same video
assert 'SECRET' not in json.dumps(call('list_posts'))
assert call('connect_account_link', platform='TikTok')['open_in_browser'].endswith('/connect/tiktok')
g = call('create_post', video_path=vid, caption='main', accounts=['instagram', 'youtube'], when='2030-02-01T10:00:00Z',
         captions={'@sanky': 'insta words'}, times={'youtube': '2030-02-01T12:00:00Z'}, facebook_tags='#a', cover_frame_seconds=1.5)
assert [x['accounts'] for x in g['posts']] == [['@sanky (Instagram)'], ['Sanky (YouTube)']], g
assert g['posts'][0]['captions'] == {'@sanky (Instagram)': 'insta words'} and g['posts'][1]['when_utc'] == '2030-02-01T12:00:00Z'
assert g['posts'][0]['cover_frame_seconds'] == 1.5 and g['posts'][0]['facebook_tags'] == '#a'
print('all MCP checks passed', file=sys.stderr)
