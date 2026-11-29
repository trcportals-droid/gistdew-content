"""Write today's GistDew posts with the Claude API (used by the daily GitHub Action).

Researches the news with Claude's web search tool, writes 3 posts in the README
format to source/<today>/posts.md and the email copy to digest.json.
tools/build_content.py then turns the posts into posts.json entries and covers.

Needs ANTHROPIC_API_KEY. Optional: GISTDEW_MODEL (default claude-sonnet-5-5),
GISTDEW_FORCE=1 to write even if today's folder already exists.
Run from the repository root.
"""
import collections
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_content import CAT_SLUGS, parse_file  # noqa: E402

API_URL = "https://api.anthropic.com/v1/messages"
MODEL = os.environ.get("GISTDEW_MODEL") or "claude-sonnet-5-5"
CATEGORIES = list(CAT_SLUGS)
TODAY = dt.datetime.now(ZoneInfo("Europe/London")).date().isoformat()
OUT_DIR = os.path.join("source", TODAY)
OUT_FILE = os.path.join(OUT_DIR, "posts.md")


def set_output(**kw):
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as f:
            for k, v in kw.items():
                f.write(f"{k}={v}\n")


def call_api(messages, system):
    body = {
        "model": MODEL,
        "max_tokens": 16000,
        "system": system,
        "messages": messages,
        "tools": [{"type": "web_search_20250305", "name": "web_search", "max_uses": 15}],
    }
    req = urllib.request.Request(
        API_URL, data=json.dumps(body).encode(), method="POST",
        headers={"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01",
                 "content-type": "application/json"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=900) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:800]
            if e.code in (429, 500, 502, 503, 529) and attempt < 3:
                print(f"API {e.code}, retrying in {30 * (attempt + 1)}s: {detail}")
                time.sleep(30 * (attempt + 1))
                continue
            sys.exit(f"API error {e.code}: {detail}")
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < 3:
                print(f"Network error, retrying: {e}")
                time.sleep(30)
                continue
            sys.exit(f"Network error: {e}")


def run_turn(messages, system):
    """Run one assistant turn (continuing through pause_turn); return its text."""
    text = []
    for _ in range(8):
        resp = call_api(messages, system)
        text += [b["text"] for b in resp["content"] if b["type"] == "text"]
        searches = sum(1 for b in resp["content"] if b["type"] == "server_tool_use")
        print(f"  stop_reason={resp['stop_reason']} searches={searches} usage={resp.get('usage')}")
        if resp["stop_reason"] == "pause_turn":
            messages.append({"role": "assistant", "content": resp["content"]})
            continue
        messages.append({"role": "assistant", "content": resp["content"]})
        return "".join(text)
    sys.exit("Model kept pausing; giving up.")


def split_output(text):
    if "=== POST ===" not in text:
        return None, None, "No '=== POST ===' blocks found in the reply."
    text = text[text.index("=== POST ==="):]
    posts_md, _, digest_part = text.partition("=== DIGEST ===")
    digest = None
    i = digest_part.find("{")
    if i >= 0:
        try:
            digest, _ = json.JSONDecoder().raw_decode(digest_part[i:])
        except json.JSONDecodeError:
            digest = None
    return posts_md.strip() + "\n", digest, None


def check(posts_md, digest, existing_slugs):
    errors = []
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        f.write(posts_md)
    try:
        posts = parse_file(OUT_FILE)
    except Exception as e:  # malformed header block
        return [f"Posts could not be parsed ({e}). Each post needs header lines, then a line with only ---, then the body."]
    if len(posts) != 3:
        errors.append(f"Expected 3 posts, got {len(posts)}.")
    cats = [p["category"] for p in posts]
    for c in cats:
        if c not in CATEGORIES:
            errors.append(f"Unknown category '{c}'. Use one of: {', '.join(CATEGORIES)}.")
    if len(set(cats)) != len(cats):
        errors.append("The 3 posts must be in 3 different categories.")
    for p in posts:
        s = p["slug"]
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", s):
            errors.append(f"Slug '{s}' must be lowercase words joined by hyphens.")
        if s in existing_slugs:
            errors.append(f"Slug '{s}' is already used; pick a new one.")
        words = len(re.findall(r"\w+", p["body"]))
        if not 600 <= words <= 1200:
            errors.append(f"'{p['title']}' is {words} words; it must be 700–1,000.")
        if not p["body"].startswith("**Quick gist:**"):
            errors.append(f"'{p['title']}' must open with a **Quick gist:** paragraph.")
        if not p["sources"]:
            errors.append(f"'{p['title']}' has no sources in 'Title|URL' format.")
        if not p["photo_query"]:
            errors.append(f"'{p['title']}' needs a photo: line.")
        if len(p["title"]) > 100:
            errors.append(f"Title too long (keep under about 90 characters): '{p['title']}'.")
    if not isinstance(digest, dict) or not all(k in digest for k in ("subject", "preview", "intro", "signoff")):
        errors.append("After the posts, write a line '=== DIGEST ===' then the digest JSON with subject, preview, intro and signoff.")
    else:
        if len(digest["subject"]) > 60:
            errors.append("Digest subject must be under 60 characters.")
        if len(digest["preview"]) > 120:
            errors.append("Digest preview must be under 120 characters.")
    return errors


def main():
    if os.path.exists(OUT_FILE) and os.environ.get("GISTDEW_FORCE") != "1":
        print(f"{OUT_FILE} already exists; nothing to do today.")
        set_output(skip="true", date=TODAY)
        return

    feed = json.load(open("posts.json", encoding="utf-8"))["posts"]
    feed.sort(key=lambda p: p["date"], reverse=True)
    existing_slugs = {p["slug"] for p in feed}
    for root, _, files in os.walk("images"):
        existing_slugs |= {f[:-4] for f in files if f.endswith(".jpg")}
    recent = "\n".join(f"- {p['date'][:10]} | {p['category']} | {p['title']} ({p['slug']})" for p in feed[:30])
    counts = collections.Counter(p["category"] for p in feed[:21])
    count_lines = ", ".join(f"{c}: {counts.get(c, 0)}" for c in CATEGORIES)
    least = min(CATEGORIES, key=lambda c: counts.get(c, 0))
    readme = open("README.md", encoding="utf-8").read()

    system = (
        "You write the daily posts and the daily email copy for GistDew (gistdew.com), a news site for "
        "Nigerians and Africans living abroad, mainly in the UK, Canada and the US. You research with the "
        "web_search tool, then write original articles. Never copy sentences from sources (one short credited "
        "quote at most), never invent facts, figures or quotes, and leave out the names of private individuals "
        "accused of wrongdoing. Your final reply must contain ONLY the posts and the digest in the exact format "
        "requested: no preamble, no commentary, no code fences.\n\nThe repository README (post format, categories, rules):\n\n"
        + readme)

    user = f"""Today is {TODAY} (UK time). Write today's 3 GistDew posts and the email copy.

Recent posts (newest first). Don't repeat these stories; a genuinely new development is fine:
{recent}

Posts per category in the last 21: {count_lines}.
Today's 3 posts must be in 3 DIFFERENT categories, and one of them must be in "{least}" (the least covered).

Research: search for news from the last 48 hours that matters to Nigerians abroad (UK/Canada/US visa and
immigration changes, naira rates and remittance rules, big Nigerian news explained for people abroad,
Afrobeats/Nollywood/celebrity news, Super Eagles and Nigerian players abroad, jobs and life abroad).
Prefer official sources (GOV.UK, canada.ca, USCIS, travel.state.gov, CBN) for rules, fees and figures;
good news sources include BBC, Punch, Vanguard, TheCable, Premium Times, BusinessDay, Nairametrics,
Channels TV, BellaNaija, Pulse, Complete Sports. One post may be an evergreen practical guide instead of news.

Each post: 700–1,000 words; opens with a "**Quick gist:**" paragraph; short paragraphs and ## subheadings;
explains what it means for someone abroad and gives practical "what to do now" steps; adds something the
original story doesn't (context, a checklist, a worked example in pounds/naira, or common mistakes);
friendly, lightly Naija tone in clear English; every fact backed by a URL in the sources: line
(format "Title|URL; Title|URL"); immigration and money posts end with an italic one-line
"general information, not advice" note. Titles in sentence case, under 90 characters. Slugs short,
lowercase, hyphenated and new. The photo: line is 2–4 plain words for a stock photo of objects or places
only (e.g. "passport laptop", "football stadium", "jollof rice") — never a person, celebrity, politician,
flag or brand. Don't put markdown links in the body; sources go in the sources: line.

Output format, exactly:
=== POST ===
title: ...
slug: ...
category: ...
tags: ...
excerpt: ...
sources: Title|https://...; Title|https://...
photo: ...
---
**Quick gist:** ...

(article)

(two more === POST === blocks)

=== DIGEST ===
{{"subject": "under 60 chars, specific, built on the most useful story, at most one emoji, no ALL CAPS",
 "preview": "under 120 chars teasing the other stories",
 "intro": "2–4 short warm sentences starting 'Good morning!', plain text, saying why today's stories matter to someone abroad",
 "signoff": "one short line, e.g. inviting readers to forward the email or reply with a story tip"}}"""

    messages = [{"role": "user", "content": user}]
    print(f"Writing posts for {TODAY} with {MODEL}; least-covered category: {least}")
    text = run_turn(messages, system)
    for attempt in range(2):
        posts_md, digest, err = split_output(text)
        errors = [err] if err else check(posts_md, digest, existing_slugs)
        if not errors:
            break
        print("Problems found:\n- " + "\n- ".join(errors))
        if attempt == 1:
            sys.exit("Posts still failed checks after a revision; nothing published.")
        messages.append({"role": "user", "content":
                         "Please fix these problems and send the complete corrected output (all 3 posts and the "
                         "digest) in the same format, with nothing else:\n- " + "\n- ".join(errors)})
        text = run_turn(messages, system)

    digest = {"date": TODAY, **{k: str(digest[k]).strip() for k in ("subject", "preview", "intro", "signoff")}}
    with open("digest.json", "w", encoding="utf-8") as f:
        json.dump(digest, f, ensure_ascii=False, indent=1)
        f.write("\n")
    titles = [p["title"] for p in parse_file(OUT_FILE)]
    print("Wrote:\n- " + "\n- ".join(titles))
    set_output(skip="false", date=TODAY)


if __name__ == "__main__":
    main()
