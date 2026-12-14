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
        for row in _rows(qid):
            if len(batch) >= MAX_PER_RUN:
                break
            if len(row) < 3:
                continue
            pid, gift_id, msg = row[0].strip(), row[1].strip(), row[2].strip()
            if not pid.startswith("P-") or pid in log or not msg:
                continue
            batch.append((pid, gift_id, msg[:800]))
        sent = 0
        if batch:
            # One message per run, in the channel's original digest shape.
            text = "*Major Gifts*\n" + "\n".join(m for _, _, m in batch)
            try:
                slack.post(text[:MAX_LEN])
            except Exception as e:  # noqa: BLE001
                print(f"  gift posts: batch failed ({type(e).__name__}: {str(e)[:100]})")
                batch = []
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            for pid, gift_id, _ in batch:
                log[pid] = {"gift_id": gift_id, "posted_at": now}
            sent = len(batch)
        LOG.write_text(json.dumps(log, indent=1, sort_keys=True) + "\n")
        if sent:
            print(f"  gift posts: {sent} posted")
        return sent
    except Exception as e:  # noqa: BLE001
        print(f"  gift posts: run failed ({type(e).__name__}: {e})")
        return 0
