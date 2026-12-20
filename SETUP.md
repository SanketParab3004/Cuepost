# Postiz Drive setup

Postiz Drive keeps your videos and post list in a **Postiz Drive** folder in your Google Drive. You add posts with a small page that runs on your PC. A free scheduled job on GitHub then posts them, even when your PC is off. When a post is due, the job streams the video from Drive to each platform.

Your platform logins are saved in a hidden app-only area of your Google Drive. Only this app can read it, and it doesn't show up in your Drive. That's how the online job can use your logins. Your Google Drive login is kept on your PC in `tokens.json` and in your GitHub repo's encrypted secrets. Don't share `tokens.json` or `config.json`.

## 1. Make your config file

Copy `config.example.json` to `config.json`. Then fill in the keys from the steps below. You only need the platforms you use. Restart the app after you edit the file.

## 2. Google (Drive and YouTube): about 10 minutes

1. Go to https://console.cloud.google.com/ and create a project, for example "Postiz Drive".
2. Go to **APIs & Services → Library**. Enable the **Google Drive API** and the **YouTube Data API v3**.
3. Go to **APIs & Services → OAuth consent screen** (also called Google Auth Platform):
   - User type: **External**. App name: anything.
   - Add your own Gmail address as a **Test user**.
   - Then set **Publishing status** to **In production**. In Testing mode, Google logs you out every 7 days. In production you'll see an "unverified app" warning when you connect. Click **Advanced → Go to app**. That's normal for a personal app.
4. Go to **Credentials → Create credentials → OAuth client ID**:
   - Type: **Web application**
   - Authorized redirect URI: `http://localhost:8792/oauth/google`
5. Copy the Client ID and Client secret into `google_client_id` and `google_client_secret`.

**About YouTube:** Google locks videos uploaded through an unaudited app to **private**. To post publicly, request an audit at https://support.google.com/youtube/contact/yt_api_form.

## 3. Meta (Instagram and Facebook Page)

Your existing Meta app (ID 2241959170030796) is already filled in.

1. Go to https://developers.facebook.com/apps, open the app, and copy the **App secret** (App settings → Basic) into `meta_app_secret`.
2. Add the **Facebook Login for Business** product. Under its settings, add `http://localhost:8792/oauth/meta` to **Valid OAuth Redirect URIs**. Meta's direct video upload, which this app uses to stream from Drive, needs this product.
3. In Facebook Login for Business, go to **Configurations → Create**. Choose a **User access token** and add the permissions `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`, `business_management`, `instagram_basic` and `instagram_content_publish`. Copy the **Configuration ID** into `meta_config_id` in `config.json`.
4. Your Instagram account must be a **Professional** (Business or Creator) account, linked to a Facebook Page.
5. While the app is in Development mode, it can post to accounts of people who have a role on the app, which includes you. You don't need an app review for your own accounts.

## 4. TikTok

1. Go to https://developers.tiktok.com/, create an app, and add the products **Login Kit** and **Content Posting API**. Turn on **Direct Post**.
2. In Login Kit, choose the **Desktop** platform. Add the redirect URI `http://localhost:8792/oauth/tiktok`.
3. Request the scopes `user.info.basic`, `user.info.profile` and `video.publish`.
4. Copy the Client key and Client secret into `tiktok_client_key` and `tiktok_client_secret`.
5. Set the TikTok account you'll post to as private. TikTok requires this while your app is unaudited.

**About TikTok:** until TikTok audits your app, every post is **private (only you)**. The app shows a note when that happens. Submit the app for audit in the developer portal to post publicly.

## 5. Run it

Double-click `start.bat`, or run `python app.py`. It opens http://localhost:8792.

1. Click **Connect Google Drive**. The app creates the **Postiz Drive** folder in your Drive.
2. Add your accounts: YouTube, Instagram/Facebook, and TikTok.
3. Pick a video. It uploads straight into your Drive. Write the caption, tick the accounts, pick a time (or leave it empty to post now), and click Schedule.

Without step 6, the app only posts while it's open on your PC.

## 6. Post with your PC off (GitHub, free)

Your code is already in the public repo **github.com/SanketParab3004/postiz-drive**. It has a job that runs every 5 minutes and posts whatever is due. The code is public, but your keys are stored as encrypted GitHub secrets that nobody else can see. Your videos and logins stay in your own Google Drive.

1. In `config.json`, set `"github_repo": "SanketParab3004/postiz-drive"`.
2. Restart the app, then click **Connect Google Drive** (or **Reconnect** if you connected it before). This gives the app access to its hidden folder. When you reconnect, the app saves the keys the online job needs into your repo's secrets automatically, using the GitHub CLI (`gh`) that's already signed in on this PC.
   - If that step fails, run `python app.py --push-secrets` in this folder.
3. Done. From now on, the PC app doesn't post anything itself. It's only for adding posts, so you can close it and turn your PC off.
   - **Post now** starts the online job straight away. It usually posts within 1 to 3 minutes.
   - A scheduled post usually goes out within 5 to 15 minutes of its time. GitHub checks every 5 minutes, but it often starts scheduled jobs late when it's busy. If the exact minute matters, schedule it a little early.
   - To see what the job did, go to the repo's **Actions** tab. Each post's result also shows on the app page.

**Cost:** free. GitHub Actions minutes are unlimited for public repos. GitHub normally switches off schedules in a public repo after 60 days without changes, but the job re-enables itself every run, so it keeps going.

**Forks:** anyone can copy the code, but copies never get your secrets, and only you can run the job.

**If you change keys later** (a new Google or TikTok secret), run `python app.py --push-secrets`.

## Good to know

- The app only sees files it put in Drive itself (the `drive.file` permission), so it can't read the rest of your Drive. Add videos through the app, not by dragging them into the Drive folder.
- If a platform fails, the post shows the reason. **Retry failed** only re-sends to the platforms that failed.
- If posting is interrupted (a crash, or GitHub's 60-minute limit), it won't re-post on its own, so you never get a double post. Check the platform, then use Retry if the post is missing.
- Offline check: `python test_app.py`
