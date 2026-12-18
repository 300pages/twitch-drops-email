# Twitch Drops Alerts

Checks [twitchdrops.app](https://twitchdrops.app) on a schedule you set for
changes to drop campaigns on a list of games you configure, and emails you a
summary when something changes. Uses the campaign list directly (not stream
scanning).

This is a personal project shared as a starter template. Click **Use this
template** above to get your own independent copy (no shared history, no
connection back to this repo), then follow the setup steps below with your
own secrets, schedule, and game list.

**If you fork instead of using "Use this template":** GitHub disables
scheduled workflows on forks by default, so the scheduled run won't start
automatically. Go to your fork's *Actions* tab, and you'll see a banner
prompting you to enable workflows, click through that and you're set.
(GitHub also auto-disables scheduled workflows on any public repo, fork or
not, after 60 days with no repo activity, a config edit or manual run
resets that clock.)

## Setup

1. **Create a Gmail App Password** (a regular Gmail password won't work for
   this) go to <https://myaccount.google.com/apppasswords>, sign in, and
   generate a 16-character app password. You'll need 2-Step Verification
   turned on for your Google account first.

2. **Add three repo secrets** go to your repo's *Settings → Secrets and
   variables → Actions → New repository secret* and add:
   - `GMAIL_USER` — the Gmail address you're sending *from*
   - `GMAIL_APP_PASSWORD` — the app password from step 1
   - `TO_EMAIL` — the address you want alerts sent *to* (can be the same as
     `GMAIL_USER` if you want to email yourself)

3. **Edit `config.json`** to list the games you actually want to track (see
   below) and set your schedule.

4. **The workflow runs automatically** every 6 hours
   (`.github/workflows/check-drops.yaml`). Most drop campaigns only run for
   one to three days, so checking every few days tends to miss them. To check
   more or less often, change the `cron` line in the workflow.

5. **First run**: the script records what's active right now and emails you
   about any campaigns it finds. After that, you'll only hear from it when a
   new campaign starts (or an existing one changes its dates or rewards).

## Adding or removing games

Edit `config.json`. Under `"games"`, each entry is a display name mapped to
one or more twitchdrops.app slugs:

```json
{
  "check_interval_days": <N>,
  "games": {
    "Fortnite": ["fortnite"]
  }
}
```

To find a slug: go to `twitchdrops.app/game/<slug>` in your browser and the
slug is whatever comes after `/game/`.

All of your personal customization, games and check frequency, lives in
this one file. `check_drops.py` itself shouldn't need to change for typical
use, which means if you keep your copy connected to this template (e.g. via
a fork rather than a fully independent "Use this template" copy), you can
pull in future fixes or improvements to the script without conflicts.

## Changing how often it checks

The `cron` line in `.github/workflows/check-drops.yaml` sets how often the
check runs (every 6 hours by default). `check_interval_days` in `config.json`
can stretch that out further: `0` checks on every run, `1` at most once a
day, and so on.

## Getting an update when a campaign ends

Set `"notify_on_end": true` in `config.json` to also get an update when a
campaign drops off the page. It's off by default, so you only hear about new
drops.

## Running a check manually

Go to the *Actions* tab → *Check Twitch Drops* → *Run workflow*. This runs
the check immediately regardless of the scheduled interval.

## How it decides something "changed", and what the email actually contains

The script reads each game's full page on twitchdrops.app
(`twitchdrops.app/game/<slug>`) and pulls out every active campaign: its
name, dates, which channels it runs on, and its rewards with their watch-time
or sub requirements. That includes campaigns that only run on specific
channels, which the short chatbot status line leaves out.

It compares campaigns by name with what it saw last time. A campaign it
hasn't seen before, or one whose dates or rewards changed, triggers an email
listing those campaigns with a link to the game page. The state file is only
rewritten (and committed) when something changed.

If a page can't be fetched or doesn't look like a twitchdrops.app game page
anymore (for example after a site redesign), the script leaves its saved
state alone and fails the run, so GitHub shows a failed workflow instead of
the tracker quietly missing drops.

## License

MIT — see `LICENSE`. Do whatever you'd like with this.
