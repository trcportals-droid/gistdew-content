"""Helpers for the daily GitHub Action that writes GistDew posts with Claude Code.

  python3 tools/daily_helper.py prompt   # writes the day's instructions for Claude to GITHUB_OUTPUT (or stdout)
  python3 tools/daily_helper.py check    # validates source/<today>/posts.md and digest.json

Today means Europe/London. Run from the repository root.
"""
import collections
import datetime as dt
import json
import os
import re
import sys
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_content import CAT_SLUGS, parse_file  # noqa: E402

CATEGORIES = list(CAT_SLUGS)
TODAY = dt.datetime.now(ZoneInfo("Europe/London")).date().isoformat()
POSTS_FILE = f"source/{TODAY}/posts.md"


def output(**kw):
    path = os.environ.get("GITHUB_OUTPUT")
    out = open(path, "a") if path else sys.stdout
    for k, v in kw.items():
        if "\n" in v:
            out.write(f"{k}<<GDEOF\n{v}\nGDEOF\n")
        else:
            out.write(f"{k}={v}\n")
    if path:
        out.close()


def load_feed():
    feed = json.load(open("posts.json", encoding="utf-8"))["posts"]
    feed.sort(key=lambda p: p["date"], reverse=True)
    return feed


def cmd_prompt():
    if os.path.exists(POSTS_FILE) and os.environ.get("GISTDEW_FORCE") != "1":
        print(f"{POSTS_FILE} already exists; nothing to do today.", file=sys.stderr)
        output(skip="true", date=TODAY)
        return
    feed = load_feed()
    recent = "\n".join(f"- {p['date'][:10]} | {p['category']} | {p['title']} ({p['slug']})" for p in feed[:30])
    counts = collections.Counter(p["category"] for p in feed[:21])
    count_line = ", ".join(f"{c}: {counts.get(c, 0)}" for c in CATEGORIES)
    least = min(CATEGORIES, key=lambda c: counts.get(c, 0))
    prompt = f"""You write today's posts and email copy for GistDew (gistdew.com), a news site for Nigerians and Africans living abroad, mainly in the UK, Canada and the US. Today is {TODAY} (UK time).

First read README.md in this repository: it defines the post format, the 7 categories and the rules. Follow it exactly.

Recent posts, newest first. Don't repeat these stories (a genuinely new development is fine), and don't reuse their slugs:
{recent}

Posts per category in the last 21: {count_line}.
Today's 3 posts must be in 3 DIFFERENT categories, and one of them must be "{least}" (the least covered).

1. Research with WebSearch and WebFetch: news from the last 48 hours that matters to Nigerians abroad (UK/Canada/US visa and immigration changes, naira rates and remittance rules, big Nigerian news explained for people abroad, Afrobeats/Nollywood/celebrity news, Super Eagles and Nigerian players abroad, jobs and life abroad). Prefer official sources (GOV.UK, canada.ca, USCIS, travel.state.gov, CBN) for rules, fees and figures. Good news sources: BBC, Punch, Vanguard, TheCable, Premium Times, BusinessDay, Nairametrics, Channels TV, BellaNaija, Pulse, Complete Sports. One post may be an evergreen practical guide instead of news.

2. Write the 3 posts to {POSTS_FILE} in the README format (=== POST === blocks). Each post: 700–1,000 words; opens with a "**Quick gist:**" paragraph; short paragraphs and ## subheadings; explains what it means for someone abroad and gives practical "what to do now" steps; adds something the original story doesn't (context, a checklist, a worked example in pounds/naira, or common mistakes); friendly, lightly Naija tone in clear English. Original writing only: never copy sentences from sources (one short credited quote at most), never invent facts, figures or quotes, and leave out names of private individuals accused of wrongdoing. Every fact backed by a URL in the sources: line. Immigration and money posts end with an italic one-line "general information, not advice" note. Titles in sentence case, under 90 characters. Slugs short, lowercase, hyphenated and new. photo: is 2–4 plain words for a stock photo of objects or places only (e.g. "passport laptop", "football stadium", "jollof rice"), never a person, celebrity, politician, flag or brand.

3. Overwrite digest.json with exactly these keys: {{"date": "{TODAY}", "subject": "under 60 characters, specific, built on the most useful story, at most one emoji, no ALL CAPS", "preview": "under 120 characters, teasing the other stories", "intro": "2–4 short warm sentences starting 'Good morning!', plain text, saying why today's stories matter to someone abroad", "signoff": "one short line, e.g. inviting readers to forward the email or reply with a story tip"}}

4. Run: python3 tools/daily_helper.py check
Fix anything it reports and run it again until it prints OK. Don't edit any other files, and don't commit: the workflow builds, commits and publishes after you finish."""
    output(skip="false", date=TODAY, prompt=prompt)


def cmd_check():
    errors = []
    if not os.path.exists(POSTS_FILE):
        sys.exit(f"FAIL: {POSTS_FILE} doesn't exist.")
    existing = {p["slug"] for p in load_feed()}
    existing |= {f[:-4] for f in os.listdir("images") if f.endswith(".jpg")}
    try:
        posts = parse_file(POSTS_FILE)
    except Exception as e:
        sys.exit(f"FAIL: couldn't parse {POSTS_FILE} ({e}). Each post needs header lines, a line with only ---, then the body.")
    if len(posts) != 3:
        errors.append(f"Expected 3 posts, found {len(posts)}.")
    cats = [p["category"] for p in posts]
    errors += [f"Unknown category '{c}'. Use one of: {', '.join(CATEGORIES)}." for c in cats if c not in CATEGORIES]
    if len(set(cats)) != len(cats):
        errors.append("The 3 posts must be in 3 different categories.")
    for p in posts:
        t = p["title"]
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", p["slug"]):
            errors.append(f"Slug '{p['slug']}' must be lowercase words joined by hyphens.")
        if p["slug"] in existing:
            errors.append(f"Slug '{p['slug']}' is already used.")
        words = len(re.findall(r"\w+", p["body"]))
        if not 650 <= words <= 1150:
            errors.append(f"'{t}' is {words} words; aim for 700–1,000.")
        if not p["body"].startswith("**Quick gist:**"):
            errors.append(f"'{t}' must open with a **Quick gist:** paragraph.")
        if not p["sources"]:
            errors.append(f"'{t}' has no sources (format: Title|URL; Title|URL).")
        if not p["photo_query"]:
            errors.append(f"'{t}' needs a photo: line.")
        if len(t) > 95:
            errors.append(f"Title too long: '{t}'.")
    try:
        d = json.load(open("digest.json", encoding="utf-8"))
        missing = [k for k in ("date", "subject", "preview", "intro", "signoff") if not d.get(k)]
        if missing:
            errors.append(f"digest.json is missing: {', '.join(missing)}.")
        if d.get("date") != TODAY:
            errors.append(f"digest.json date must be {TODAY}.")
        if len(d.get("subject", "")) > 60:
            errors.append("digest.json subject must be under 60 characters.")
        if len(d.get("preview", "")) > 120:
            errors.append("digest.json preview must be under 120 characters.")
    except (OSError, json.JSONDecodeError) as e:
        errors.append(f"digest.json is missing or not valid JSON ({e}).")
    if errors:
        print("FAIL:\n- " + "\n- ".join(errors))
        sys.exit(1)
    print("OK: " + " | ".join(f"{p['category']}: {p['title']}" for p in posts))


if __name__ == "__main__":
    {"prompt": cmd_prompt, "check": cmd_check}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: sys.exit(__doc__))()
