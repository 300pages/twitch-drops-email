"""
Checks twitchdrops.app for changes to drop campaigns on a configured list of
games, and emails a summary when a new campaign starts (or, optionally, when
one ends).

It reads each game's full page (twitchdrops.app/game/<slug>), so it sees every
active campaign, including ones only open on specific channels, with its
dates, channels and rewards.

The GitHub Actions schedule decides how often it runs. check_interval_days in
config.json can stretch that out further (0 means check on every run). Pass
FORCE_RUN=true as an env var (or trigger via workflow_dispatch) to check
immediately regardless of the last run time.

All personal customization lives in config.json (which games to track, and
how many days between checks) — this file shouldn't need to change for
typical use, which keeps forks easy to update from upstream.
"""

import json
import os
import re
import smtplib
import sys
from datetime import datetime, timedelta, timezone
from email.mime.text import MIMEText

import requests
from bs4 import BeautifulSoup

CONFIG_FILE = "config.json"
STATE_FILE = "state.json"
DEFAULT_CHECK_INTERVAL_DAYS = 3
GAME_PAGE = "https://twitchdrops.app/game/{slug}"
REQUEST_TIMEOUT = 30
USER_AGENT = "twitch-drops-email (+https://github.com/300pages/twitch-drops-email)"
MAX_CHANNELS_IN_EMAIL = 10

# "Dec 11 – Dec 30" (also accepts a plain hyphen or en dash, and a year)
DATE_RANGE_RE = re.compile(
    r"[A-Z][a-z]{2} \d{1,2}(?:, \d{4})? [–—-] [A-Z][a-z]{2} \d{1,2}(?:, \d{4})?"
)
# Reward requirement lines on the page: "Watch 30m", "Watch 1h 30m", "2 subs"
REQUIREMENT_RE = re.compile(r"^(Watch \d.*|\d+ subs?|\d+ gifted subs?)$", re.I)
# A short date badge that can trail a reward name: "Dec 26"
SHORT_DATE_RE = re.compile(r"^[A-Z][a-z]{2} \d{1,2}$")


def load_json(path, default):
    if os.path.exists(path):
        with open(path, "r") as f:
            return json.load(f)
    return default


def save_json(path, data):
    with open(path, "w") as f:
        json.dump(data, f, indent=2)


def is_due(state, interval_days):
    if os.environ.get("FORCE_RUN", "").lower() == "true":
        print("FORCE_RUN set, running regardless of schedule.")
        return True
    last_checked = state.get("last_checked")
    if not last_checked:
        return True
    last_dt = datetime.fromisoformat(last_checked)
    due_at = last_dt + timedelta(days=interval_days)
    now = datetime.now(timezone.utc)
    if now >= due_at:
        return True
    print(f"Not due yet. Next check at {due_at.isoformat()} (now {now.isoformat()}).")
    return False


class ParseError(Exception):
    pass


def fetch_game_page(slug):
    url = GAME_PAGE.format(slug=slug)
    try:
        resp = requests.get(url, timeout=REQUEST_TIMEOUT, headers={"User-Agent": USER_AGENT})
        resp.raise_for_status()
        return resp.text
    except requests.RequestException as e:
        print(f"  ! Failed to fetch {slug}: {e}")
        return None


def _lines(el):
    return [s for s in (t.strip() for t in el.get_text("\n").split("\n")) if s]


def parse_game_page(html):
    """Return the list of active campaigns on a twitchdrops.app game page.

    Each campaign is {"name", "dates", "channels": [...], "rewards": [...]}.
    Raises ParseError if the page doesn't look like a game page, so a site
    redesign shows up as a failed run instead of a silent "no drops".
    """
    soup = BeautifulSoup(html, "html.parser")
    root = soup.find("main") or soup

    heading = None
    for h in root.find_all(re.compile(r"^h[1-4]$")):
        text = h.get_text(" ", strip=True).lower()
        if text == "no active drops":
            return []
        if text == "active campaigns":
            heading = h
            break
    if heading is None:
        raise ParseError("no 'Active Campaigns' or 'No Active Drops' heading found")

    # Rewards: the reward cards come before the Active Campaigns heading.
    # Each card reads: name, requirement, campaign name.
    rewards_by_campaign = {}
    before = []
    for s in heading.find_all_previous(string=True):
        if s.find_parent("main") is not root and root.name == "main":
            break
        t = s.strip()
        if t:
            before.append(t)
    before.reverse()
    for i, line in enumerate(before):
        if not REQUIREMENT_RE.match(line) or i == 0 or i + 1 >= len(before):
            continue
        name = before[i - 1]
        if SHORT_DATE_RE.match(name) and i >= 2:
            name = before[i - 2]
        campaign = before[i + 1]
        rewards_by_campaign.setdefault(campaign, []).append(f"{name} ({line})")

    # Campaigns: each campaign block in the section has a "Channels:" label.
    section = heading.parent
    campaigns = []
    for label in section.find_all(string=re.compile(r"^\s*Channels:\s*$")):
        label_el = label.parent
        channels_el = label_el.parent
        block = channels_el
        while block is not None and block is not section and not DATE_RANGE_RE.search(block.get_text(" ")):
            block = block.parent
        if block is None or block is section:
            continue
        lines = _lines(block)
        name = lines[0]
        dates = DATE_RANGE_RE.search(block.get_text(" ")).group(0)
        channels = [c.strip(" ,") for c in _lines(channels_el) if c.strip() != "Channels:"]
        channels = [c for c in channels if c]
        campaigns.append(
            {
                "name": name,
                "dates": dates,
                "channels": channels,
                "rewards": rewards_by_campaign.get(name, []),
            }
        )

    if not campaigns:
        raise ParseError("found 'Active Campaigns' but couldn't read any campaigns under it")
    return campaigns


def campaign_key(c):
    return c["name"]


def describe_campaign(c):
    channels = c["channels"]
    if len(channels) > MAX_CHANNELS_IN_EMAIL:
        shown = ", ".join(channels[:MAX_CHANNELS_IN_EMAIL])
        channel_text = f"{shown} and {len(channels) - MAX_CHANNELS_IN_EMAIL} more"
    else:
        channel_text = ", ".join(channels) or "not listed"
    parts = [f"{c['name']} ({c['dates']})", f"  Channels: {channel_text}"]
    if c["rewards"]:
        parts.append("  Rewards: " + "; ".join(c["rewards"]))
    return "\n".join(parts)


def send_email(subject, body):
    gmail_user = os.environ.get("GMAIL_USER")
    gmail_app_password = os.environ.get("GMAIL_APP_PASSWORD")
    to_email = os.environ.get("TO_EMAIL")

    if not all([gmail_user, gmail_app_password, to_email]):
        print("Missing GMAIL_USER, GMAIL_APP_PASSWORD, or TO_EMAIL secret — skipping email, printing instead:\n")
        print(subject)
        print(body)
        return

    msg = MIMEText(body)
    msg["Subject"] = subject
    msg["From"] = gmail_user
    msg["To"] = to_email

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(gmail_user, gmail_app_password)
        server.sendmail(gmail_user, [to_email], msg.as_string())
    print(f"Email sent to {to_email}.")


def main():
    config = load_json(CONFIG_FILE, {"games": {}})
    games = config.get("games", {})
    interval_days = config.get("check_interval_days", DEFAULT_CHECK_INTERVAL_DAYS)
    notify_on_end = config.get("notify_on_end", False)

    if not games:
        print(f"No games configured in {CONFIG_FILE} — nothing to do.")
        return

    state = load_json(STATE_FILE, {"last_checked": None, "campaigns": {}})
    # Older versions of this script kept a chatbot status line per slug under
    # "data". That format isn't comparable, so drop it.
    state.pop("data", None)
    state.setdefault("campaigns", {})

    if not is_due(state, interval_days):
        return

    print(f"Checking {sum(len(v) for v in games.values())} slug(s) across {len(games)} game(s)...")

    changes = []  # (display_name, slug, kind, campaign)
    failures = []
    new_campaigns_state = dict(state["campaigns"])

    for display_name, slugs in games.items():
        for slug in slugs:
            print(f"  Fetching {display_name} ({slug})...")
            html = fetch_game_page(slug)
            if html is None:
                failures.append(slug)
                continue  # leave old state untouched
            try:
                current = parse_game_page(html)
            except ParseError as e:
                print(f"  ! Couldn't read the {slug} page: {e}")
                failures.append(slug)
                continue

            print(f"    {len(current)} active campaign(s)")
            previous = {campaign_key(c): c for c in state["campaigns"].get(slug, [])}
            current_by_key = {campaign_key(c): c for c in current}

            for key, c in current_by_key.items():
                old = previous.get(key)
                if old is None:
                    changes.append((display_name, slug, "New", c))
                elif old.get("dates") != c["dates"] or sorted(old.get("rewards", [])) != sorted(c["rewards"]):
                    changes.append((display_name, slug, "Updated", c))
            if notify_on_end:
                for key, c in previous.items():
                    if key not in current_by_key:
                        changes.append((display_name, slug, "Ended", c))

            new_campaigns_state[slug] = current

    if new_campaigns_state != state["campaigns"]:
        # Only write state when something changed, so frequent runs don't
        # make a commit every time.
        state["campaigns"] = new_campaigns_state
        state["last_checked"] = datetime.now(timezone.utc).isoformat()
        save_json(STATE_FILE, state)

    if changes:
        new_games = sorted({d for d, _, kind, _ in changes if kind == "New"})
        if new_games:
            summary = "new drops for " + ", ".join(new_games)
        else:
            summary = f"{len(changes)} change(s) detected"
        subject = f"Twitch Drops update: {summary}"

        body_parts = ["Something changed for the games you're tracking:", ""]
        for display_name, slug, kind, c in changes:
            body_parts.append(f"— {display_name}: {kind.lower()} campaign —")
            body_parts.append(describe_campaign(c))
            body_parts.append(GAME_PAGE.format(slug=slug))
            body_parts.append("")
        send_email(subject, "\n".join(body_parts))
    else:
        print("No changes detected.")

    if failures:
        # Fail the run so GitHub flags it, instead of quietly missing drops.
        print(f"Couldn't check: {', '.join(failures)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
