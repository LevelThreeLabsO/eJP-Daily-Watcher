"""Slack delivery for the Gifts Tracker, which cannot post to its own channel.

#ejp-content-collection-test is a Slack Connect (externally shared) channel, and Slack
refuses MCP connector actions there. From 7 to 14 December every tracker run hit that
wall, so five verified gifts (Koum $50M among them) sat in the Sheet unposted. Incoming
webhooks still work in that channel, and SLACK_GIFTS is one, so the posting happens here:

  * the tracker appends each finished message to the Post queue sheet (shared view-only
    by link; only Sheet editors can write to it), one row per message:
    Post ID | Gift ID | Message (Slack mrkdwn) | Queued at;
  * every newswire run reads it as CSV and posts any Post ID not yet in gift_posts.json,
    oldest first, then records it there. The tracker reads gift_posts.json from raw
    GitHub to learn what went out.

A failed post is not recorded, so it is retried on the next run. Never raises.
"""
from __future__ import annotations

import csv
import io
import json
import re
import os
from datetime import datetime, timezone
from pathlib import Path

import requests

from .slack_client import SlackClient

LOG = Path(__file__).resolve().parent.parent / "gift_posts.json"
MAX_PER_RUN = 6
MAX_LEN = 3500


def _load() -> dict:
    try:
        return json.loads(LOG.read_text())
    except Exception:  # noqa: BLE001
        return {}


def _rows(qid: str) -> list[list[str]]:
    r = requests.get(f"https://docs.google.com/spreadsheets/d/{qid}/export?format=csv",
                     timeout=20)
    r.raise_for_status()
    return list(csv.reader(io.StringIO(r.text)))[1:]


from .fetcher import _resolve  # noqa: E402


def _link(msg: str) -> str:
    """The article a post links to, normalised so the same story compares equal."""
    m = re.search(r"<(https?://[^|>\s]+)\|", msg)
    if not m:
        return ""
    u = m.group(1).split("#")[0].split("?")[0].rstrip("/").lower()
    return re.sub(r"^https?://(www\.)?", "", u)


def run() -> int:
    qid = os.environ.get("POST_QUEUE_ID", "").strip()
    if not qid:
        return 0
    try:
        slack = SlackClient("SLACK_GIFTS")
        if not slack.configured:
            print("  gift posts: SLACK_GIFTS not set")
            return 0
        log, batch = _load(), []
        # Hard guards (staff decisions, 16 Dec): the same article never goes out twice,
        # and an eJP story is never posted to eJP. Skipped rows are recorded so they
        # are not retried.
        seen = {e.get("url") for e in log.values() if isinstance(e, dict) and e.get("url")}
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        queue = _rows(qid)
        for row in queue:  # posts made before URLs were logged
            if len(row) >= 3 and row[0].strip() in log and not log[row[0].strip()].get("url"):
                seen.add(_link(row[2]))
        for row in queue:
            if len(batch) >= MAX_PER_RUN:
                break
            if len(row) < 3:
                continue
            pid, gift_id, msg = row[0].strip(), row[1].strip(), row[2].strip()
            if not pid.startswith("P-") or pid in log or not msg or pid in {b[0] for b in batch}:
                continue
            url = _link(msg)
            if not pid.startswith(("P-weekly", "P-monthly")):
                reason = ("ejp story" if "ejewishphilanthropy.com" in url
                          else "article already posted" if url and url in seen else "")
                if reason:
                    log[pid] = {"gift_id": gift_id, "skipped": reason, "url": url, "at": stamp}
                    print(f"  gift posts: skipped {pid} ({reason})")
                    continue
                if url:
                    seen.add(url)
            # Never send a Google News redirect: swap in the publisher's own URL.
            for g in set(re.findall(r"https?://news\.google\.com/[^\s|>)]+", msg)):
                real = _resolve(g)
                if real != g:
                    msg = msg.replace(g, real)
            batch.append((pid, gift_id, url, msg[:3000] if pid.startswith(("P-weekly", "P-monthly")) else msg[:800]))
        # Gifts go out together under one header, in the channel's original digest
        # shape; weekly/monthly reports go out on their own, as written.
        gifts = [b for b in batch if not b[0].startswith(("P-weekly", "P-monthly"))]
        reports = [b for b in batch if b not in gifts]
        messages = ([("*Major Gifts*\n" + "\n".join(m for _, _, _, m in gifts), gifts)] if gifts else [])
        messages += [(b[3], [b]) for b in reports]
        sent = 0
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for text, rows in messages:
            try:
                slack.post(text[:MAX_LEN])
            except Exception as e:  # noqa: BLE001
                print(f"  gift posts: post failed ({type(e).__name__}: {str(e)[:100]})")
                continue
            for pid, gift_id, url, _ in rows:
                log[pid] = {"gift_id": gift_id, "posted_at": now, "url": url}
            sent += len(rows)
        LOG.write_text(json.dumps(log, indent=1, sort_keys=True) + "\n")
        if sent:
            print(f"  gift posts: {sent} posted")
        return sent
    except Exception as e:  # noqa: BLE001
        print(f"  gift posts: run failed ({type(e).__name__}: {e})")
        return 0
