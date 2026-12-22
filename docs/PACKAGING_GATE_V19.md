# v1.9.0 — Packaging gate, widened gate, native video, per-asset metrics

Ram's decisions (22 Dec 2026): title/keywords/tags/thumbnail score 90%
before publish sign-off; legs/adaptations of an already-approved
flagship auto-publish without a second tap; new claims, offers, pricing
and clients still need his tap; paid promotion stays off.

## Packaging gate (`services/packaging_gate.py`)

Deterministic 0–100 score computed from the queue item itself. No
provider calls, no invented inputs: a missing input scores zero for its
component, or the component is excluded when it does not apply.

| Component | Max | Rule |
|---|---|---|
| title_length | 20 | Full at 40–60 chars; linear falloff to 0 at 0 / 110 chars |
| topic_phrase | 30 | Exact phrase matches of the comma-separated topic string in the title: 1 = 60%, 2 = 85%, 3+ = 100%. Excluded when no topic string is set |
| caps_ratio | 15 | Full at ≤30% uppercase letters; linear to 0 at 60%+ |
| stat_hook | 15 | Full when the title carries a number/percentage |
| tags | 10 | ≥10 tags full (7) + topic-phrase coverage (3). Video/search surfaces or when tags supplied |
| thumbnail | 10 | Present = full. Video surfaces (YouTube, LinkedIn native video) or when a thumbnail field exists |

Components renormalise over applicable components. Below the bar (90)
the item is flagged `packaging_hold` with reasons, recorded on the
queue row (`packaging_score`, `packaging_hold`, `packaging_json`) and
surfaced in `GET /api/approvals/queue` (`packaging` + `packaging_bar`).

The gate flags; it never silently blocks an item Ram approved
(GO-full override precedent). It does hold widened-gate auto-approval:
a below-bar seeded leg stays `pending_approval` for Ram instead of
publishing automatically.

## Widened gate (auto-approve)

When growth drafts seed legs from a source publication that is an
already-approved flagship (its detection approval approved/executed, or
a matching executed `publish_post`), `publish_post` legs auto-approve
with `approved_by='system/widened-gate'`, a decision note naming the
source (`platform:external_id`), and an audit entry
(`approval.widened_gate_auto`). Seal/ownership verification is identical
to manual approval; if the seal cannot be computed, or packaging is
below bar, the item stays pending. Kill switch:
`TAPAS_WIDENED_GATE_AUTO_APPROVE=false`.

Everything else — new claims, unseeded items, `distribution_review`
legs — still requires Ram's explicit approval. There is no
auto-comment/auto-like/auto-follow code and paid promotion is
hard-coded off.

## LinkedIn short native video

A YouTube flagship also seeds a `linkedin_native_video`
`distribution_review` leg. Prepare it with a local short video
(`media.video_path` under `TAPAS_MEDIA_ROOT`); the file digest is bound
into the approval seal exactly like YouTube uploads. Publishing uses
the LinkedIn Videos API (initializeUpload → part upload →
finalizeUpload → post with `content.media`) under the existing
`w_member_social` scope. If LinkedIn refuses (scope/product), the leg
fails with the explicit blocked reason — never a fake success.

## Per-asset metrics

Analytics sync normalises provider payloads into `asset_metrics` rows
keyed `register_key = "<platform>:<external_id>"` (YouTube per-video,
Bluesky, X, Mastodon, SoundCloud). Only provider-returned figures are
stored; missing metrics stay null (unobtainable, never estimated).

- `GET /api/analytics/assets?platform=&limit=` — JSON rows
- `GET /api/analytics/assets.csv` — register-ready CSV export
- `POST /api/analytics/assets/{register_key}/enquiries` — manual/CRM
  business-enquiry attribution (`business_enquiries`, `enquiry_source`);
  audited, never inferred

## Bluesky discovery

Public AppView calls use `https://api.bsky.app` (verified 200
unauthenticated from the VM; `public.api.bsky.app` returns 403).
