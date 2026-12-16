"""eJP's own recent stories, for the Gifts Tracker.

The tracker cannot reach ejewishphilanthropy.com, but it needs eJP for two things:

  * **Confirmation.** A gift eJP has reported is a verified gift. Hecht's $2M to Sapir
    was an eJP exclusive and sat "Pending" for a week because the tracker could not
    read eJP and had no other source.
  * **The Friday self-audit.** Each week the tracker compares the Daily Phil's Major
    Gifts section with its own ledger and reports what it missed. The 14 December audit
    found 11 of 13 Jewish-cause gifts missed or stuck, and only by doing it by hand.

So each run writes newswire/ejp_recent.json (date, title, link for the last 21 days:
public headlines, kept in the clear) and returns the Daily Phil URLs of the last 8 days
for the fetcher, which stores their text encrypted like any other page.

Never raises.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .fetcher import UA

try:  # browser TLS fingerprint; the eJP API 403s a plain python-requests client
    from curl_cffi import requests as _http
    _KW = {"impersonate": "chrome"}
except ImportError:  # pragma: no cover
    import requests as _http
    _KW = {"headers": {"User-Agent": UA}}

OUT = Path(__file__).resolve().parent.parent / "ejp_recent.json"
API = "https://ejewishphilanthropy.com/wp-json/wp/v2/posts"
DAYS = 21


def _plain(h: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", h or ""))).strip()


def _major_gifts(days: int = 8) -> list[dict]:
    """Each item in the last `days` of Daily Phil "Major Gifts" sections, one per gift.

    The tracker's miss check needs the items themselves: titles alone hid that Daily Phil
    ran Shashua's NIS 3M and the Jewish Agency's NIS 175M fund on 14 Dec, which we never
    logged. Public text, a sentence each, so it is kept in the clear.
    """
    import re
    try:
        after = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT00:00:00")
        r = _http.get(API, timeout=30, **_KW, params={
            "after": after, "per_page": 20, "search": "your daily phil",
            "_fields": "date,link,title,content"})
        r.raise_for_status()
        out = []
        for p in r.json():
            if "your-daily-phil" not in p["link"]:
                continue
            c = p["content"]["rendered"]
            m = re.search(r"(?i)major gifts", c)
            if not m:
                continue
            seg = c[m.end():m.end() + 8000]
            nxt = re.search(r"(?i)<h[1-6]", seg)
            if nxt:
                seg = seg[:nxt.start()]
            text = html.unescape(re.sub(r"<[^>]+>", " ", seg))
            text = re.sub(r"\s+", " ", text).replace(" ‘s", "’s").strip()
            for item in re.split(r"…+|\.\.\.", text):
                item = item.strip(" .")
                if len(item) > 40:
                    out.append({"date": p["date"][:10], "edition": p["link"], "item": item[:500]})
        return out
    except Exception as e:  # noqa: BLE001
        print(f"  ejp index: major gifts skipped ({type(e).__name__}: {str(e)[:100]})")
        return []


# A headline that may be a gift. Deliberately loose: about one eJP story a day trips
# it, and the tracker screens. Missing one costs a post; a false hit costs a minute.
GIFT_WORDS = re.compile(
    r"(?i)(\$\s?\d|₪\s?\d|\bNIS\s?\d|\d+(\.\d+)?\s?(m|million|billion)\b|\bgifts?\b|"
    r"\bgives?\b|\bgave\b|\bdonat|\bpledg|\bendow|\bbequest|\bcommits?\b|\bgrants?\b)")
HANDOFF_DAYS = 2
HANDOFF_ENABLED = False  # the tracker posts only gifts announced in the last 48 hours


def _is_gift_story(title: str) -> bool:
    if title.startswith("Your Daily Phil"):
        return False  # its Major Gifts lines go in one by one instead
    if GIFT_WORDS.search(title):
        return True
    try:
        from .score import Scorer
        global _SCORER
        _SCORER = globals().get("_SCORER") or Scorer()
        return _SCORER.route(title)[0] == "major_gift"
    except Exception:  # noqa: BLE001
        return False


def _hand_off(rows: list[dict], gifts: list[dict]) -> list[str]:
    """Give the tracker eJP's own gift stories and Daily Phil Major Gifts lines as
    candidates, the run they appear. Until 15 Dec they reached it only through the
    tracker's miss check, which is how the Grass $20M to Bar-Ilan (an eJP exclusive,
    in no other outlet) sat unlogged until someone asked. Returns the story URLs, so
    the fetcher can have each page in the cache before the tracker's next run."""
    from . import candidates as handoff
    cut = (datetime.now(timezone.utc) - timedelta(days=HANDOFF_DAYS)).strftime("%Y-%m-%d")
    entries = []
    for x in rows:
        if x["date"] >= cut and _is_gift_story(x["title"]):
            entries.append({"title": x["title"], "url": x["url"], "publisher_url": x["url"],
                            "outlet": "eJewishPhilanthropy", "published": x["date"],
                            "snippet": x.get("excerpt", "")[:400], "source_key": "ejp"})
    for g in gifts:
        if g["date"] >= cut:
            tag = hashlib.sha1(g["item"].encode()).hexdigest()[:10]
            entries.append({"title": g["item"][:200], "url": f'{g["edition"]}#major-gift-{tag}',
                            "publisher_url": g["edition"],
                            "outlet": "eJewishPhilanthropy (Daily Phil, Major Gifts)",
                            "published": g["date"], "snippet": g["item"][:500],
                            "source_key": "dailyphil"})
    # 16 Dec: eJP stories are never posted to eJP, so they no longer go to the tracker
    # as candidates. Their pages are still fetched, for the tracker's fact checks.
    story_urls = [e["url"] for e in entries if e["source_key"] == "ejp"]
    entries = [] if not HANDOFF_ENABLED else entries
    try:
        doc = handoff.load()
        n = handoff.add_raw(doc, entries)
        if n:
            handoff.save(doc)
            print(f"  ejp index: handed {n} eJP gift item(s) to the tracker")
    except Exception as e:  # noqa: BLE001
        print(f"  ejp index: hand-off skipped ({type(e).__name__}: {str(e)[:100]})")
    return story_urls


def run() -> list[str]:
    try:
        after = (datetime.now(timezone.utc) - timedelta(days=DAYS)).strftime("%Y-%m-%dT00:00:00")
        posts = []
        for page in range(1, 4):
            r = _http.get(API, timeout=30, **_KW, params={
                "after": after, "per_page": 100, "page": page,
                "_fields": "date,link,title,excerpt"})
            if r.status_code == 400:
                break
            r.raise_for_status()
            batch = r.json()
            posts += batch
            if len(batch) < 100:
                break
        rows = [{"date": p["date"][:10], "title": html.unescape(p["title"]["rendered"]),
                 "url": p["link"]} for p in posts]
        excerpts = {p["link"]: _plain((p.get("excerpt") or {}).get("rendered", "")) for p in posts}
        rows.sort(key=lambda x: x["date"], reverse=True)
        gifts = _major_gifts()
        OUT.write_text(json.dumps({"updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                   "posts": rows, "major_gifts": gifts},
                                  indent=1, ensure_ascii=False) + "\n")
        stories = _hand_off([{**x, "excerpt": excerpts.get(x["url"], "")} for x in rows], gifts)
        cut = (datetime.now(timezone.utc) - timedelta(days=8)).strftime("%Y-%m-%d")
        return stories + [x["url"] for x in rows
                          if x["title"].startswith("Your Daily Phil") and x["date"] >= cut]
    except Exception as e:  # noqa: BLE001
        print(f"  ejp index: skipped ({type(e).__name__}: {str(e)[:100]})")
        return []
