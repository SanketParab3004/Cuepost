# Cuepost setup

Cuepost keeps your videos and post list in a **Cuepost** folder in your Google Drive. You add posts with a small page that runs on your PC. A free scheduled job on GitHub then posts them to Instagram, Facebook, TikTok and YouTube, even when your PC is off.

## Start it

Double-click `start.bat`. Cuepost opens in your browser at http://localhost:8792.

The first time, the **Setup** screen opens by itself. You can reopen it any time with the **Setup** button at the top right. It walks you through each platform, with links to the right pages and redirect addresses you can copy. You paste your keys into the boxes and click **Save**. You never have to edit a file.

1. **Google** (Drive and YouTube): create a Google Cloud project, turn on two APIs, and make a login key.
2. **Meta** (Instagram and your Facebook Page): your app ID is already filled in. Add your app secret and a Configuration ID.
3. **TikTok**: create a developer app and paste its key and secret.
4. **Post with your PC off**: tick the box. Cuepost fills in your repo (SanketParab3004/Cuepost).

After saving, click **Connect Google Drive**, then add YouTube, Instagram / Facebook and TikTok. When you connect Google Drive, Cuepost sends the keys the online job needs to your GitHub repo's encrypted secrets, using the GitHub sign-in already on this PC.

## Every day

1. Double-click `start.bat`.
2. Click **Create Post**, or click an empty slot in the calendar to start at that time.
3. Pick the channels at the top, write the caption, then click **Insert video**. It uploads into your Google Drive.
4. Optional, under the caption:
   - **Captions: Different per channel** gives each channel its own caption. Leave one empty to use the main caption.
   - **Time: Different per channel** gives a channel its own time. Each different time shows as its own post in the calendar.
   - **Facebook settings** has a **Title** for the reel, and **Tags**, which adds hashtags to the end of the Facebook caption only.
   - **Thumbnail:** **Cover image** (upload any picture, or use a frame of the video) is the cover on YouTube, Instagram and Facebook; YouTube only allows it on phone-verified channels. **Pick a cover frame** sets the Instagram cover when there's no cover image. On TikTok you pick the cover when you post the draft. Facebook covers need the Facebook connection made after this feature was added, so reconnect Facebook once if a post says the cover was not set.
5. Set the date and time and click **Add to calendar**, or click **Post now**.
6. Close it and turn your PC off if you like. With online posting on, GitHub checks every 5 minutes, so posts usually go out within 5 to 15 minutes of their time. **Post now** starts the job straight away.
7. Green posts went out and red ones didn't. Click a post to edit it, or to see what happened; **Retry failed** re-sends only to the platforms that failed. The list button at the top right shows everything as a list.

Cuepost moves each video (and its thumbnail) to the Google Drive trash 24 hours after it has posted on every channel, unless another post still needs it. Turn this off in Setup under **Keep Google Drive tidy**. Deleting a post in Cuepost also moves its video and thumbnail to the trash, unless another post uses them. Drive keeps trashed files for 30 days.

## Limits from the platforms

- **YouTube:** Google keeps uploads from an unreviewed app private. To post publicly, ask Google for an audit at https://support.google.com/youtube/contact/yt_api_form.
- **TikTok:** TikTok only lets reviewed public apps post by themselves, and it doesn't approve personal tools. So Cuepost sends each TikTok video to your TikTok inbox as a draft at its scheduled time. You get a notification; open the draft, paste the caption (copy it from the post in Cuepost) and tap Post. The TikTok app needs Login Kit and Content Posting API with the video.upload scope.
- **Google sign-in:** set your Google consent screen to **In production**, not Testing. In Testing, Google signs you out every 7 days. You'll see an "unverified app" warning when you connect. Click **Advanced**, then **Go to app**.

## Good to know

- Keys are saved only on this PC, in `config.json`. That file is never uploaded to GitHub. Secret fields show as empty after you save, but the saved value is kept.
- Your platform logins are saved in a hidden, app-only area of your Google Drive. That lets the online job use them. Only Cuepost can read it.
- Cuepost can only see videos you add through it, not anything you drag into the Drive folder yourself.
- If posting gets interrupted, Cuepost never re-posts on its own, so you won't get duplicates. Check the platform, then use **Retry failed** if the post is missing.
- The repo is public, but your keys are encrypted GitHub secrets that nobody else can see, and copies of the repo never get them.
- If GitHub's free minutes or settings ever change, you can untick online posting in Setup. Cuepost then posts from your PC while the app is open.
- Offline self-check: `python test_app.py`

## Let Claude run Cuepost

On the Setup tab, open **Let Claude run Cuepost** and copy the line for Claude Code, or the snippet for Claude Desktop. Claude can then check your queue, upload a video from your PC, write the caption, schedule it, and edit, cancel or retry posts. Signing in to accounts still happens in the app, because it needs a browser. The full list of tools is in README.md.
