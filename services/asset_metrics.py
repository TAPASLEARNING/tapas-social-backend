"""v1.9 per-asset measurement — pure extraction + CSV shaping.

Analytics sync payloads are normalised into per-asset rows keyed by
``register_key = "<platform>:<external_id>"`` so they join to the
post-performance register. Only figures a provider actually returned
are carried; missing metrics stay None (recorded unobtainable, never
estimated). Business enquiries are manual/CRM-fed only — extraction
never sets them.
"""
from __future__ import annotations

import csv
import io
from typing import Any

FIELDS = ("register_key", "platform", "external_id", "url", "title",
          "collected_at", "impressions", "views", "watch_time_minutes",
          "retention_percent", "engagement", "likes", "comments", "shares",
          "business_enquiries", "enquiry_source", "provenance")


def _num(value: Any):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    try:
        return int(str(value).replace(",", ""))
    except (TypeError, ValueError):
        try:
            return float(str(value))
        except (TypeError, ValueError):
            return None


def _row(platform, external_id, url=None, title=None, provenance=None, **metrics):
    if not external_id:
        return None
    row = {f: None for f in FIELDS}
    row.update(platform=platform, external_id=str(external_id),
               register_key=f"{platform}:{external_id}", url=url,
               title=title, provenance=provenance)
    for key, value in metrics.items():
        if key in row:
            row[key] = _num(value)
    likes, comments, shares = row["likes"], row["comments"], row["shares"]
    parts = [v for v in (likes, comments, shares) if v is not None]
    if row["engagement"] is None and parts:
        row["engagement"] = sum(parts)
    return row


def extract_assets(provider: str, data: Any) -> list[dict]:
    """Normalise one provider sync payload into per-asset rows."""
    if not isinstance(data, dict):
        return []
    prov = data.get("provenance")
    rows: list[dict] = []
    # Explicit assets list (YouTube per-video sync builds this).
    for a in data.get("assets") or []:
        if isinstance(a, dict):
            r = _row(provider, a.get("external_id") or a.get("id"), a.get("url"),
                     a.get("title"), prov,
                     impressions=a.get("impressions"), views=a.get("views"),
                     watch_time_minutes=a.get("watch_time_minutes"),
                     retention_percent=a.get("retention_percent"),
                     engagement=a.get("engagement"), likes=a.get("likes"),
                     comments=a.get("comments"), shares=a.get("shares"))
            if r:
                rows.append(r)
    if provider == "bluesky":
        handle = data.get("handle") or ""
        for p in data.get("posts") or []:
            uri = p.get("uri") or ""
            rkey = uri.rsplit("/", 1)[-1] if uri else ""
            r = _row(provider, uri, f"https://bsky.app/profile/{handle}/post/{rkey}" if rkey else None,
                     (p.get("text") or "")[:150] or None, prov,
                     likes=p.get("likes"), comments=p.get("replies"), shares=p.get("reposts"))
            if r:
                rows.append(r)
    elif provider == "x":
        for p in data.get("recent_posts") or []:
            m = p.get("public_metrics") or {}
            r = _row(provider, p.get("id"),
                     f"https://x.com/i/web/status/{p.get('id')}" if p.get("id") else None,
                     (p.get("text") or "")[:150] or None, prov,
                     impressions=m.get("impression_count"), likes=m.get("like_count"),
                     comments=m.get("reply_count"),
                     shares=(m.get("retweet_count") or 0) + (m.get("quote_count") or 0)
                     if m.get("retweet_count") is not None else None)
            if r:
                rows.append(r)
    elif provider == "mastodon":
        for s in data.get("recent_statuses") or []:
            r = _row(provider, s.get("id"), s.get("url"), None, prov,
                     likes=s.get("favourites"), comments=s.get("replies"),
                     shares=s.get("reblogs"))
            if r:
                rows.append(r)
    elif provider == "soundcloud":
        for t in data.get("tracks") or []:
            r = _row(provider, t.get("id"), t.get("permalink_url"), t.get("title"), prov,
                     views=t.get("playback_count"), likes=t.get("likes_count"))
            if r:
                rows.append(r)
    # De-duplicate by register_key, last wins.
    seen: dict[str, dict] = {}
    for r in rows:
        seen[r["register_key"]] = r
    return list(seen.values())


def to_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(FIELDS), extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({f: ("" if row.get(f) is None else row.get(f)) for f in FIELDS})
    return buf.getvalue()
