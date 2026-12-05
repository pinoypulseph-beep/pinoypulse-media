# Pinoy Pulse PH posting robot

Runs on GitHub Actions every hour, free, with no PC needed:

- **Every 3 hours (PH time):** posts up to 3 new Philippine stories.
- **The hours in between:** posts only big national news (a story 3 or more outlets are carrying).
- **Each story becomes:** a Reel (published right away) and a photo post (scheduled 15–75 minutes later).
- **Claude reads each article** and writes the Taglish text using only the article's facts, with attribution. It skips opinion pieces, thin stories and anything that could identify a minor or a victim.
- **Daily cap:** 12 stories (24 posts). Facebook allows 30 API reels per Page per day.
- **No repeats:** `state.json` remembers every posted story, and the robot updates it itself.

Settings are in `robot.json`. The secrets live only in GitHub's encrypted secrets, never in files.

## Current status (Dec 2026)

**The robot is OFF on purpose.** Posts are written by Claude in the Claude app and published through Windsor after your OK. The robot waits for the Claude API identity check, which needs a physical government photo ID (residence card pending).

**To switch it on later:**
1. Do the identity check at <https://platform.claude.com> (Billing), add credits, create a key, and save it as the `ANTHROPIC_API_KEY` secret (step 2 below). Pick a model in `robot.json` (`claude-sonnet-5-5` at about 16 stories a day ≈ US$20/month, or `claude-haiku-5-5` for about US$1–3).
2. On your PC, run `python push_robot.py`. This sends the latest "already posted" list, so the robot won't repeat stories Claude posted through Windsor.
3. In the Claude app, go to **Scheduled** and **pause** "Pinoy Pulse PH – news check", so the two don't both post.
4. Do the test run (step 3 below), then turn on `ROBOT_LIVE` (step 4).

Facebook access (`FB_PAGE_ID`, `FB_PAGE_TOKEN`) is already set up and verified.

## One-time setup

### 1. Facebook Page access (about 15 minutes)

1. At <https://developers.facebook.com/apps/creation/>, create an app. Pick the use case **"Manage everything on your Page"**. At the business step, choose **"I don't want to connect a business portfolio yet"**.
2. In the app dashboard, open **Customize the "Manage everything on your Page" use case** and **Add** `pages_manage_posts` and `pages_read_engagement`.
3. In **App settings → Basic**, note the **App ID**. You'll copy the **App Secret** later.
4. Open <https://developers.facebook.com/tools/explorer>. Pick your app and **User Token**, add the permissions `pages_show_list`, `pages_read_engagement` and `pages_manage_posts`, then click **Generate Access Token**. In the popup, **select the Pinoy Pulse Page**.
5. On your PC, in the project folder, run:

   ```powershell
   python pinoy_news.py setup-token
   ```

   Type the App ID. For the App Secret and the token, copy each one when asked and press Enter. **Don't paste.** At the end it shows `FB_PAGE_ID` and puts the never-expiring Page token on your clipboard.

### 2. GitHub secrets

Go to **Settings → Secrets and variables → Actions → New repository secret** (<https://github.com/pinoypulseph-beep/pinoypulse-media/settings/secrets/actions/new>) and add:

| Name | Value |
|---|---|
| `FB_PAGE_ID` | the number setup-token showed |
| `FB_PAGE_TOKEN` | paste (setup-token copied it for you) |
| `ANTHROPIC_API_KEY` | a key from <https://platform.claude.com/settings/keys> (Claude API account with credits, separate from a claude.ai plan) |

Without `ANTHROPIC_API_KEY`, the robot still runs, but it uses the outlet's English headline plus its first summary sentence instead of Taglish writing.

### 3. Test run (publishes nothing)

Go to **Actions → Pinoy Pulse robot → Run workflow** and leave **Dry run** ticked. When it finishes, open the run and download **dry-run-posts**. It has the photos, reels, captions and safe-zone check images exactly as they would be posted.

### 4. Go live

Go to **Settings → Secrets and variables → Actions → Variables → New repository variable**, set the name to `ROBOT_LIVE` and the value to `true`. From the next hour on, the robot posts by itself.

**To stop it:** change `ROBOT_LIVE` to `false`, or open **Actions → Pinoy Pulse robot → ⋯ → Disable workflow**.

## Good to know

- Check the Page now and then. Nobody reviews posts before they go out.
- In the Meta app, posts made while the app is in **Development** mode may only be visible to you. After the first live post, open it in a private window. If the public can't see it, switch the app to **Live** in its dashboard (Meta asks for a privacy policy URL and an app icon).
- GitHub's scheduled runs can start 5–30 minutes late when GitHub is busy.
- A Facebook password change can cancel the Page token. If that happens, run setup-token again and update `FB_PAGE_TOKEN`.
