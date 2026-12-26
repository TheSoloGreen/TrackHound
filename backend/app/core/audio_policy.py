"""Exact removal warnings and a revision for the policy the user reviewed."""

from dataclasses import asdict
import hashlib
import json

from app.core.preference_engine import EVALUATION_VERSION


def policy_revision(engine, keep_languages, is_anime, tracks):
    policy = {"preferences": asdict(engine.preferences), "keep_languages": sorted(keep_languages),
              "is_anime": is_anime, "evaluation_version": EVALUATION_VERSION}
    # A review changes the effective language without changing last_scanned.
    policy["verified_languages"] = sorted((t["index"], t["verified_language"])
                                          for t in tracks if t.get("verified_language"))
    if engine.profile:
        policy["profile"] = engine.profile.model_dump()
    return hashlib.sha256(json.dumps(policy, sort_keys=True).encode()).hexdigest()


def removal_warnings(engine, tracks, keep_indices, is_anime, default_index=None):
    original = {issue.code for issue in engine.evaluate_detailed(tracks, is_anime)}
    retained = [track for track in tracks if track["index"] in keep_indices]
    if default_index is not None:
        retained = [dict(t, is_default=t["index"] == default_index) for t in retained]
    from app.core.audio_roles import audio_role
    warnings = [issue.message for issue in engine.evaluate_detailed(retained, is_anime) if issue.code not in original]
    if (any(t.get("is_default") for t in tracks) and not any(t.get("is_default") for t in retained)
            and not any("No default audio" in warning for warning in warnings)):
        warnings.append("This would remove the default flag. Choose another default or confirm no default.")
    if any(audio_role(t) == "main" for t in tracks) and not any(audio_role(t) == "main" for t in retained):
        warnings.append("This would remove all main audio. Keep at least one main track.")
    return warnings


def policy_indices(engine, tracks, is_anime):
    """Language matches only. Batch plans add default and untagged protections before deciding."""
    from app.core.audio_fixer import build_keep_audio_track_indices
    from app.core.audio_roles import audio_role
    keep = set(engine.keep_languages) | engine.required_languages(is_anime)
    if engine.profile:
        keep.update(engine.profile.follow_audio)
    if engine.profile and engine.profile.default_language:
        keep.add(engine.profile.default_language)
    if engine.profile and not (keep - {"und"}):
        # Inventory-only and subtitle-only rules give no basis for removing audio.
        return sorted(t["index"] for t in tracks)
    indices = set(build_keep_audio_track_indices(tracks, sorted(keep)))
    if engine.profile and engine.profile.commentary in ("keep", "review"):
        indices.update(t["index"] for t in tracks if audio_role(t) == "commentary")
    return sorted(indices)


def suggested_indices(engine, tracks, is_anime):
    from app.core.audio_roles import audio_role
    indices = policy_indices(engine, tracks, is_anime)
    if (any(audio_role(t) == "main" for t in tracks) and
            not any(t["index"] in indices and audio_role(t) == "main" for t in tracks)):
        # An unmatched rule must not suggest leaving only supplementary tracks.
        return sorted(t["index"] for t in tracks)
    return indices
