"""The hand-off file between the newswire and the Gifts Tracker.

The newswire is good at FINDING gifts — sixty-odd feeds every 15 minutes, keyword
scoring measured against eJP's archive. It cannot VERIFY them: verification means
opening the recipient's own press release, matching donor/amount/type, finding a second
independent source, and checking the ledger for duplicates. That is a reading job, and
the Gemini free tier (~40 calls a day) cannot do it at this volume.

So the work splits. Every gift-shaped item the newswire admits is appended here, and
this file is committed to the PUBLIC repo every run. An hourly Claude scheduled task
reads it from raw.githubusercontent.com, verifies each candidate against the Gifts
Tracker instructions (gifts_tracker/INSTRUCTIONS.md), keeps the ledger in a Google
Sheet, and posts verified gifts to the Major Gifts channel one per message.

This file is append-and-expire only. The tracker never writes back to it — it records
which candidate ids it has processed in the Sheet — so there is exactly one writer.

Every candidate goes in, including those with no Jewish word in the headline. The
scope test ("from a donor with a documented record of Jewish giving") is the
tracker's to make with web search, which is far better at it than a headline-only
model call, so the old Gemini screen is bypassed in candidates mode.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import state

FILE = Path(__file__).resolve().parent.parent / "gift_candidates.json"
KEEP_DAYS = 14      # long enough for a tracker outage of several days to be recovered
MAX_ENTRIES = 1500  # a runaway feed must not bloat a file committed every 15 minutes


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None


def load() -> dict:
    if not FILE.exists():
        return {"updated": None, "candidates": []}
    try:
        doc = json.loads(FILE.read_text())
        if isinstance(doc, dict) and isinstance(doc.get("candidates"), list):
            return doc
    except Exception:  # noqa: BLE001 — a corrupt file must not stop the newswire
        pass
    return {"updated": None, "candidates": []}


def candidate_id(url: str) -> str:
    """Stable, short, and the same for the same URL on every run."""
    return "c" + state.key_hash(url)[:12]


def add(doc: dict, items) -> int:
    """Append items not already present. Returns how many were new."""
    have = {c.get("id") for c in doc["candidates"]}
    stamp = _now().isoformat(timespec="seconds")
    added = 0
    t0 = time.monotonic()
    for i in items:
        cid = candidate_id(i.url)
        if cid in have:
            continue
        # Hand the tracker the publisher's URL, not a Google News redirect, so the
        # post links the real source. Budgeted so a slow decoder can't stall the run.
        publisher_url = i.url
        if "news.google.com" in i.url and time.monotonic() - t0 < 60:
            from .fetcher import _resolve
            publisher_url = _resolve(i.url)
        axes = list(getattr(i, "axes", None) or [])
        doc["candidates"].append({
            "id": cid,
            "title": i.title,
            "url": i.url,
            "publisher_url": publisher_url,
            "outlet": i.outlet,
            "published": i.published.isoformat(timespec="seconds") if i.published else None,
            "found_at": stamp,
            "snippet": (i.body or "")[:400],
            "jewish_signal": "jewish" in axes,
            "axes": axes,
            "score": int(getattr(i, "score", 0) or 0),
            "source_key": i.source_key,
        })
        have.add(cid)
        added += 1
    return added


def add_raw(doc: dict, entries: list[dict]) -> int:
    """Append ready-made candidate dicts (eJP's own stories and Daily Phil Major Gifts
    lines, from src/ejpindex.py) not already present. Returns how many were new."""
    have = {c.get("id") for c in doc["candidates"]}
    stamp = _now().isoformat(timespec="seconds")
    added = 0
    for e in entries:
        cid = candidate_id(e["url"])
        if cid in have:
            continue
        doc["candidates"].append({"id": cid, "found_at": stamp, "jewish_signal": True,
                                  "axes": ["giving"], "score": 10, **e})
        have.add(cid)
        added += 1
    return added


def prune(doc: dict) -> None:
    cutoff = _now() - timedelta(days=KEEP_DAYS)
    kept = [c for c in doc["candidates"] if (_parse(c.get("found_at")) or _now()) >= cutoff]
    doc["candidates"] = kept[-MAX_ENTRIES:]


def save(doc: dict) -> None:
    prune(doc)
    doc["updated"] = _now().isoformat(timespec="seconds")
    doc["note"] = ("Gift candidates found by the eJP newswire. NOT verified. Consumed by "
                   "the hourly Gifts Tracker; see gifts_tracker/INSTRUCTIONS.md.")
    FILE.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
