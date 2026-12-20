# Cuepost

Schedule your short videos to Instagram, Facebook, TikTok and YouTube Shorts. Your videos and post list live in your own Google Drive, and a free GitHub Actions job posts them on time, even when your PC is off.

- **Runs on your PC:** Python 3, no packages to install. Start it with `start.bat` or `python app.py`. It opens at http://localhost:8792.
- **Setup inside the app:** paste your Google, Meta and TikTok keys on the Setup tab, then connect your accounts. Details in [SETUP.md](SETUP.md).
- **Posts with your PC off:** `.github/workflows/post.yml` runs every 5 minutes on GitHub. Your keys are stored as encrypted repo secrets.
- **Claude can run it:** an MCP server is included (see below).

## Let Claude run Cuepost (MCP)

`mcp_server.py` is a local MCP server over stdio. It gives an AI model such as Claude these tools:

| Tool | What it does |
| --- | --- |
| `cuepost_status` | Shows what's set up: keys, Google Drive, connected accounts, and whether posting works with your PC off |
| `list_accounts` | Lists the accounts you can post to |
| `connect_account_link` | Gives the link a person opens to connect an account (the sign-in needs a browser) |
| `upload_video` | Uploads a video file from this PC into your Cuepost Drive folder |
| `create_post` | Posts now or schedules a video to one or more accounts |
| `list_posts` | Lists your queue and how each platform went (`upcoming`, `posted`, `attention`, `all`) |
| `edit_post` | Changes the caption, time, accounts or YouTube title of a post that hasn't gone out yet |
| `cancel_post` | Removes a post from the queue (the video stays in Drive) |
| `retry_post` | Retries a failed post, only on the platforms that failed |

Keys and login tokens never appear in tool output. Connect Google Drive once in the app first.

The Setup tab shows these snippets with your own paths filled in, ready to copy.

**Claude Code**

```
claude mcp add cuepost --scope user -- python "D:\path\to\Cuepost\mcp_server.py"
```

**Claude Desktop:** in Settings, go to Developer, then Edit config, and add this inside `"mcpServers"`. Then restart Claude.

```json
"cuepost": { "command": "python", "args": ["D:\\path\\to\\Cuepost\\mcp_server.py"] }
```

Then ask, for example: *"Post D:\Reels\snow.mp4 to Instagram and TikTok tomorrow at 7pm with a caption about why snow squeaks."*

## Checks

```
python test_app.py
python test_mcp.py
```
