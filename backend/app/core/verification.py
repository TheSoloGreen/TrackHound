"""Non-destructive language decisions scoped to a scanned file and track."""
from datetime import datetime, timezone
from hashlib import sha256
import json

from fastapi import HTTPException

from app.core.analyzer import FAILED_ANALYSIS
from app.core.recovery import identity


def file_identity(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def require_unchanged(file):
    try:
        current = identity(file.file_path)
    except (ValueError, OSError) as exc:
        raise HTTPException(409, "Cannot verify this file. Rescan it before reviewing language.") from exc
    if file.analysis_version == FAILED_ANALYSIS or current != file.source_identity:
        raise HTTPException(409, "Rescan this file to verify its identity before changing language.")
    return current


def signature(track):
    evidence = [track.get(key) for key in ("index", "language_raw", "codec", "channels", "title")]
    return sha256(json.dumps(evidence).encode()).hexdigest()


def review_language(file, track, language, user_id):
    reviews = list(file.language_reviews or [])
    for i, review in enumerate(reviews):
        if review["index"] == track.track_index and review["status"] == "active":
            reviews[i] = dict(review, status="superseded" if language else "cleared")
    if language:
        evidence = dict(index=track.track_index, language_raw=track.language_raw, codec=track.codec,
                        channels=track.channels, title=track.title)
        reviews.append(dict(index=track.track_index, language=language, language_raw=track.language_raw,
                            measured=track.language, status="active", reviewer=user_id,
                            verified_at=datetime.now(timezone.utc).isoformat(), signature=signature(evidence)))
    file.language_reviews = retained_reviews(reviews)
    track.verified_language = language


def retained_reviews(reviews):
    return [r for r in reviews if r["status"] != "active"][-100:] + [r for r in reviews if r["status"] == "active"]


def reconcile_tracks(file, info, tracks):
    """A replacement or changed track invalidates verification, including a same-size replacement."""
    current = file_identity(info)
    evidence = {t["index"]: signature(t) for t in tracks if "index" in t}
    reviews, active = [], {}
    for review in file.language_reviews or []:
        if review["status"] == "active":
            index = review["index"]
            if file.source_identity != current or evidence.get(index) != review["signature"]:
                review = dict(review, status="stale")
            else:
                active[index] = review["language"]
        reviews.append(review)
    if reviews:
        file.language_reviews = retained_reviews(reviews)
    if getattr(file, "hash_identity", None) != current:
        file.content_sha256 = file.hash_identity = None
    file.source_identity = current
    return active, [dict(track, language=active.get(track.get("index"), track.get("language")),
                         verified_language=active.get(track.get("index"))) for track in tracks]


def public_reviews(file):
    return [{k: v for k, v in review.items() if k != "signature"} for review in file.language_reviews or []]


def track_evidence(track):
    return {"index": track.track_index, "language": track.verified_language or track.language,
            "verified_language": track.verified_language, "measured_language": track.language,
            **{key: getattr(track, key) for key in (
                "language_raw", "codec", "channels", "channel_layout", "bitrate", "is_default", "is_forced", "title")}}
