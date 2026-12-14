"""Page fetching for the Gifts Tracker, which cannot reach the open web itself.

The tracker runs as a Claude cloud task whose sandbox only resolves an allowlist of
hosts — GitHub, Google APIs, Slack. Every news site and press-release wire fails with
ENOTFOUND, through curl and WebFetch alike. Between 2 and 6 December that meant 514
candidates processed and nothing verified: the Koum $50M to the Oshman Family JCC sat as
"Single source" for four days because no page about it could be opened.

GitHub Actions has the open internet and the tracker can read raw.githubusercontent.com,
so this runner does the fetching:

  * every new gift candidate's article is fetched as it is handed off (Google News
    redirects resolved to the publisher's URL first);
  * any other page the tracker needs (a press release, an About page) it requests by
    appending the URL to the Fetch queue sheet, which is shared view-only by link and
    read here as CSV. It holds URLs and nothing else.

Text goes to newswire/fetched/<key>.enc, AES-256 encrypted with FETCH_KEY (a repo secret
that the tracker's prompt also carries), because this repo is public and must not hold
readable copies of other people's articles. index.json lists key → url/status in the
clear: URLs are public anyway, and the tracker needs to know what is ready.

Never raises. A fetch failure costs that page; a total failure costs this run's
fetches; neither touches the newswire.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

DIR = Path(__file__).resolve().parent.parent / "fetched"
INDEX = DIR / "index.json"
KEEP_DAYS = 14
MAX_PER_RUN = 25
BUDGET_SECONDS = 120
MAX_CHARS = 15000
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


def key_for(url: str) -> str:
    """The tracker computes the same: sha1 of the URL exactly as given, first 16 hex."""
    return hashlib.sha1(url.strip().encode("utf-8")).hexdigest()[:16]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _load_index() -> dict:
    try:
        return json.loads(INDEX.read_text())
    except Exception:  # noqa: BLE001
        return {}


def _resolve(url: str) -> str:
    """Google News redirect → publisher URL. Returns the input if it can't."""
    if "news.google.com" not in url:
        return url
    try:
        from googlenewsdecoder import gnewsdecoder
        out = gnewsdecoder(url, interval=0)
        if out and (out.get("success") or out.get("status")) and out.get("decoded_url"):
            return out["decoded_url"]
    except Exception as e:  # noqa: BLE001
        print(f"  fetch: google news decode failed: {type(e).__name__}")
    return url


def _links(html: str, base: str) -> str:
    """Anchor text → href for substantive links. Extraction drops link lists, and a
    press-release index page is nothing but one: without this the tracker can see that
    a release exists but not where to queue it."""
    import html as htmllib
    import re
    from urllib.parse import urljoin
    out, seen = [], set()
    for href, inner in re.findall(r'(?is)<a\s[^>]*?href="([^"#]+)"[^>]*>(.*?)</a>', html):
        text = htmllib.unescape(re.sub(r"(?s)<[^>]+>", " ", inner))
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) < 25 or href.startswith(("mailto:", "javascript:", "tel:")):
            continue
        full = urljoin(base, htmllib.unescape(href))
        if full in seen:
            continue
        seen.add(full)
        out.append(f"- {text[:150]} -> {full}")
        if len(out) >= 60:
            break
    return ("\n\nLINKS ON THIS PAGE:\n" + "\n".join(out)) if out else ""


def _cap(url: str) -> int:
    # A Daily Phil edition runs ~60K characters and its Major Gifts section sits near
    # the end; the tracker's weekly self-audit needs all of it.
    return 90000 if "ejewishphilanthropy.com/your-daily-phil" in url else MAX_CHARS


def _extract(html: str, url: str) -> str:
    return _extract_text(html, url)[:_cap(url)] + _links(html, url)


def _extract_text(html: str, url: str) -> str:
    try:
        import trafilatura
        text = trafilatura.extract(html, url=url, include_comments=False,
                                   include_tables=True, favor_recall=True)
        if text and len(text) > 200:
            return text
    except Exception:  # noqa: BLE001
        pass
    # Crude fallback: strip tags.
    import re
    text = re.sub(r"(?is)<(script|style|noscript).*?</\1>", " ", html)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _get(url: str):
    """Browser-impersonating GET (curl_cffi): Times of Israel and others 403 plain requests."""
    try:
        from curl_cffi import requests as cr
        return cr.get(url, impersonate="chrome", timeout=20, allow_redirects=True)
    except ImportError:
        return requests.get(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"},
                            timeout=20, allow_redirects=True)


def _retry_due(e: dict) -> bool:
    """Failed fetches get up to 3 tries, an hour apart: blocks are sometimes transient."""
    if "attempts" not in e:
        return True  # fetched before link lists were kept: refetch once
    if e.get("status") != "error" or e.get("attempts", 1) >= 3:
        return False
    try:
        return _now() - datetime.fromisoformat(e["fetched_at"]) > timedelta(hours=1)
    except Exception:  # noqa: BLE001
        return False


_CHALLENGE = ("Just a moment...", "Just a quick check", "cf-browser-verification",
              "Attention Required! | Cloudflare", "captcha-delivery.com", "px-captcha")


def _challenge(html: str) -> bool:
    head = html[:5000]
    return any(c in head for c in _CHALLENGE)


def _via_reader(url: str) -> str | None:
    """Jina's reader fetches from its own network. Gets past some datacenter blocks
    (not Cloudflare's interactive challenge — Times of Israel stays unreadable)."""
    try:
        r = requests.get(f"https://r.jina.ai/{url}", timeout=40,
                         headers={"User-Agent": UA, "X-Return-Format": "text"})
        t = r.text or ""
        if r.status_code >= 400 or _challenge(t) or "CAPTCHA" in t[:600] or len(t) < 400:
            return None
        return t
    except Exception:  # noqa: BLE001
        return None


def _encrypt(plain: str, key: str) -> str:
    r = subprocess.run(
        ["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-a", "-A", "-pass", "env:FETCH_KEY"],
        input=plain.encode("utf-8"), capture_output=True, env={**os.environ, "FETCH_KEY": key},
        check=True)
    return r.stdout.decode("ascii")


def _queue_urls() -> list[str]:
    qid = os.environ.get("FETCH_QUEUE_ID", "").strip()
    if not qid:
        return []
    try:
        r = requests.get(f"https://docs.google.com/spreadsheets/d/{qid}/export?format=csv",
                         timeout=20, headers={"User-Agent": UA})
        r.raise_for_status()
        rows = list(csv.reader(io.StringIO(r.text)))
        return [row[0].strip() for row in rows[1:] if row and row[0].strip().startswith("http")]
    except Exception as e:  # noqa: BLE001
        print(f"  fetch: queue unreadable ({type(e).__name__}: {str(e)[:80]})")
        return []


def run(candidate_urls: list[str]) -> int:
    """Fetch what is wanted and not yet held. Returns how many pages were written."""
    key = os.environ.get("FETCH_KEY", "").strip()
    if not key:
        print("  fetch: FETCH_KEY not set; skipping page fetches")
        return 0
    try:
        DIR.mkdir(exist_ok=True)
        index = _load_index()
        # Queue requests first: the tracker is waiting on those specifically.
        wanted = []
        for u in _queue_urls() + list(candidate_urls):
            if u in wanted:
                continue
            e = index.get(key_for(u))
            if e is None or _retry_due(e):
                wanted.append(u)
        start, written = time.monotonic(), 0
        for url in wanted[:MAX_PER_RUN]:
            if time.monotonic() - start > BUDGET_SECONDS:
                break
            k = key_for(url)
            entry = {"url": url, "fetched_at": _now().isoformat(timespec="seconds"),
                     "attempts": (index.get(k) or {}).get("attempts", 0) + 1}
            try:
                final = _resolve(url)
                entry["final_url"] = final
                r = _get(final)
                entry["http"] = r.status_code
                entry["final_url"] = r.url
                text = None
                if r.status_code < 400 and not _challenge(r.text):
                    text = _extract(r.text, r.url)
                else:
                    text = _via_reader(entry["final_url"])
                    if text:
                        entry["via"] = "reader"
                if not text:
                    entry["status"] = "error"
                    if r.status_code < 400:
                        entry["error"] = "bot challenge page"
                else:
                    text = text[:_cap(url) + 12000]
                    blob = f"URL: {url}\nFINAL_URL: {entry['final_url']}\nFETCHED: {entry['fetched_at']}\n\n{text}"
                    (DIR / f"{k}.enc").write_text(_encrypt(blob, key) + "\n")
                    entry["status"] = "ok"
                    entry["chars"] = len(text)
                    written += 1
            except Exception as e:  # noqa: BLE001
                entry["status"] = "error"
                entry["error"] = f"{type(e).__name__}: {str(e)[:120]}"
            index[k] = entry
        # Prune: two weeks covers the hold queue's working life.
        cutoff = _now() - timedelta(days=KEEP_DAYS)
        for k, e in list(index.items()):
            try:
                when = datetime.fromisoformat(e.get("fetched_at", ""))
            except ValueError:
                when = _now()
            if when < cutoff:
                (DIR / f"{k}.enc").unlink(missing_ok=True)
                del index[k]
        INDEX.write_text(json.dumps(index, indent=1, sort_keys=True) + "\n")
        if wanted:
            print(f"  fetch: {written} page(s) written, {len(wanted)} wanted")
        return written
    except Exception as e:  # noqa: BLE001
        print(f"  fetch: run failed ({type(e).__name__}: {e})")
        return 0
