"""v1.9 packaging gate — deterministic pre-publish packaging score.

Ram's bar (22 Dec 2026): title, keywords/tags and thumbnail score 90%
before publish sign-off. This module computes an honest, reproducible
0-100 score from the item itself. It never calls a provider and never
invents inputs: a missing input scores zero for its component (or is
excluded when the component does not apply to the surface, see below).

Scoring formula (components renormalised over applicable components):

  title_length      20  Full marks for 40-60 chars; linear falloff to 0
                        at 0 chars (below) and 110 chars (above).
  topic_phrase      30  Exact phrase matches (case-insensitive substring)
                        of the item's comma-separated topic string in the
                        title. 1 match = 60% of component, 2 = 85%,
                        3+ = 100%. Excluded when no topic string is set.
  caps_ratio        15  Full marks when uppercase letters are <=30% of
                        alphabetic characters; linear to 0 at 60%+.
  stat_hook         15  Full marks when the title carries a number or
                        percentage (verified-stat hook); else 0.
  tags              10  Tag count/coverage: >=10 tags full, scaled below;
                        bonus coverage when tags contain topic phrases.
                        Applicable to video/search surfaces (youtube) or
                        whenever tags are present in the payload.
  thumbnail         10  Thumbnail present (path or URL) = full; absent = 0.
                        Applicable to video surfaces (youtube, linkedin
                        native video) or whenever a thumbnail field exists.

Items scoring below BAR (90) are flagged packaging_hold with reasons.
The gate flags and records; it does not silently block an item Ram has
already approved (GO-full override precedent). Auto-approved widened-gate
legs below the bar are held instead of published.
"""
from __future__ import annotations

import re
from typing import Any

BAR = 90.0
_VIDEO_PLATFORMS = {"youtube"}


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def extract_inputs(payload: Any, row_title: str = "", platform: str = "") -> dict:
    payload = payload if isinstance(payload, dict) else {}
    media = payload.get("media") if isinstance(payload.get("media"), dict) else {}
    growth = payload.get("growth") if isinstance(payload.get("growth"), dict) else {}
    title = _text(media.get("title")) or _text(payload.get("title")) or _text(row_title)
    # Growth-draft queue titles are "Review distribution: x" wrappers; the
    # real packaging title is the source flagship title in the text.
    if title.lower().startswith(("review distribution:", "prepared distribution:")):
        first = _text(payload.get("text")).split("\n")[0].strip()
        if first:
            title = first
    topic = (_text(payload.get("topic")) or _text(payload.get("topic_string"))
             or _text(media.get("topic")) or _text(growth.get("topic")))
    tags = media.get("tags", payload.get("tags"))
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    elif isinstance(tags, list):
        tags = [str(t).strip() for t in tags if str(t).strip()]
    else:
        tags = []
    thumbnail = (_text(media.get("thumbnail_path")) or _text(media.get("thumbnail_url"))
                 or _text(media.get("thumbnail")) or _text(payload.get("thumbnail_path"))
                 or _text(payload.get("thumbnail_url")) or _text(payload.get("thumbnail")))
    native_video = bool(media.get("video_path")) and (platform or "").lower() == "linkedin"
    return {"title": title, "topic": topic, "tags": tags,
            "thumbnail": thumbnail, "native_video": native_video,
            "has_tags_field": "tags" in media or "tags" in payload,
            "has_thumbnail_field": any(k in media or k in payload for k in
                                       ("thumbnail_path", "thumbnail_url", "thumbnail"))}


def score_packaging(payload: Any, row_title: str = "", platform: str = "") -> dict:
    inp = extract_inputs(payload, row_title, platform)
    title, topic, tags = inp["title"], inp["topic"], inp["tags"]
    plat = (platform or "").lower()
    components: dict[str, dict] = {}
    reasons: list[str] = []

    # title length (20)
    n = len(title)
    if 40 <= n <= 60:
        length_pts = 20.0
    elif n < 40:
        length_pts = 20.0 * n / 40.0
    else:
        length_pts = max(0.0, 20.0 * (110 - n) / 50.0)
    components["title_length"] = {"points": round(length_pts, 1), "max": 20, "chars": n}
    if length_pts < 20:
        reasons.append(f"title length {n} chars (ideal 40-60)")

    # topic phrase match (30) — only when a topic string exists
    phrases = [p.strip().lower() for p in topic.split(",") if p.strip()]
    if phrases:
        low = title.lower()
        matched = [p for p in phrases if p in low]
        frac = {0: 0.0, 1: 0.6, 2: 0.85}.get(len(matched), 1.0)
        components["topic_phrase"] = {"points": round(30 * frac, 1), "max": 30,
                                      "matched": matched, "phrases": phrases}
        if not matched:
            reasons.append("title contains no exact topic phrase")
        elif len(matched) < 3:
            reasons.append(f"title matches {len(matched)} topic phrase(s); 3+ earns full marks")

    # caps ratio (15)
    alpha = [c for c in title if c.isalpha()]
    caps = (sum(1 for c in alpha if c.isupper()) / len(alpha)) if alpha else 0.0
    caps_pts = 15.0 if caps <= 0.30 else max(0.0, 15.0 * (0.60 - caps) / 0.30)
    components["caps_ratio"] = {"points": round(caps_pts, 1), "max": 15,
                                "caps_percent": round(caps * 100, 1)}
    if caps > 0.30:
        reasons.append(f"shouty title: {caps*100:.0f}% caps (bar <=30%)")

    # stat hook (15)
    has_stat = bool(re.search(r"\d", title))
    components["stat_hook"] = {"points": 15.0 if has_stat else 0.0, "max": 15,
                               "present": has_stat}
    if not has_stat:
        reasons.append("no number/stat hook in title")

    # tags (10) — video/search surfaces or when tags supplied
    if plat in _VIDEO_PLATFORMS or inp["has_tags_field"]:
        count_pts = min(1.0, len(tags) / 10.0) * 7.0
        tag_blob = " | ".join(tags).lower()
        coverage = sum(1 for p in phrases if p in tag_blob)
        coverage_pts = 3.0 if (not phrases or coverage >= 2) else (1.5 if coverage == 1 else 0.0)
        components["tags"] = {"points": round(count_pts + coverage_pts, 1), "max": 10,
                              "count": len(tags), "topic_phrases_covered": coverage}
        if len(tags) < 10:
            reasons.append(f"only {len(tags)} tags (10+ earns full marks)")

    # thumbnail (10) — video surfaces or when a thumbnail field exists
    if plat in _VIDEO_PLATFORMS or inp["native_video"] or inp["has_thumbnail_field"]:
        present = bool(inp["thumbnail"])
        components["thumbnail"] = {"points": 10.0 if present else 0.0, "max": 10,
                                   "present": present}
        if not present:
            reasons.append("no thumbnail set")

    earned = sum(c["points"] for c in components.values())
    possible = sum(c["max"] for c in components.values())
    score = round(100.0 * earned / possible, 1) if possible else 0.0
    return {"score": score, "bar": BAR, "packaging_hold": score < BAR,
            "reasons": reasons, "components": components,
            "title": title, "topic": topic or None}
