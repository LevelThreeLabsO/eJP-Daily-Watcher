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

import html
import json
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


def run() -> list[str]:
    try:
        after = (datetime.now(timezone.utc) - timedelta(days=DAYS)).strftime("%Y-%m-%dT00:00:00")
        posts = []
        for page in range(1, 4):
            r = _http.get(API, timeout=30, **_KW, params={
                "after": after, "per_page": 100, "page": page,
                "_fields": "date,link,title"})
            if r.status_code == 400:
                break
            r.raise_for_status()
            batch = r.json()
            posts += batch
            if len(batch) < 100:
                break
        rows = [{"date": p["date"][:10], "title": html.unescape(p["title"]["rendered"]),
                 "url": p["link"]} for p in posts]
        rows.sort(key=lambda x: x["date"], reverse=True)
        OUT.write_text(json.dumps({"updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                   "posts": rows, "major_gifts": _major_gifts()},
                                  indent=1, ensure_ascii=False) + "\n")
        cut = (datetime.now(timezone.utc) - timedelta(days=8)).strftime("%Y-%m-%d")
        return [x["url"] for x in rows
                if x["title"].startswith("Your Daily Phil") and x["date"] >= cut]
    except Exception as e:  # noqa: BLE001
        print(f"  ejp index: skipped ({type(e).__name__}: {str(e)[:100]})")
        return []
