"""Resolve a validated account snapshot without probing media or querying per file."""

from pathlib import Path

from sqlalchemy import and_, select

from app.core.preference_engine import AudioPreferences, PreferenceEngine
from app.core.user_settings import load_user_settings
from app.models.entities import ProfileAssignment, ReviewProfile, ScanLocation, Show
from app.models.viewing import ProfileRules


def profile_engine(rules, source, profile_id=None):
    prefs = AudioPreferences(require_english_non_anime=False, require_japanese_anime=False,
                             require_dual_audio_anime=False, check_default_track=rules.check_default,
                             preferred_codecs=rules.preferred_codecs)
    return PreferenceEngine(prefs, profile=rules, source=source, keep=rules.keep_languages, profile_id=profile_id)


class PolicyBook:
    def __init__(self, preferences, viewing=None):
        self.default = profile_engine(viewing.account, "account") if viewing else PreferenceEngine(
            AudioPreferences(**preferences.model_dump(exclude={"audio_track_keep_languages"})),
            keep=preferences.audio_track_keep_languages)
        self.types = {kind: profile_engine(rules, kind) for kind in ("movie", "tv", "anime")
                      if viewing and (rules := getattr(viewing, kind))}
        self.media_types = {}
        self.shows = {}
        self.folders = {}

    def resolve(self, path, show_id, media_type=None):
        if show_id in self.shows:
            return self.shows[show_id]
        if self.folders:
            for parent in Path(path).parents:
                if parent in self.folders:
                    return self.folders[parent]
        return self.types.get(media_type or self.media_types.get(show_id), self.default)


async def load_policies(db, uid, settings=None):
    settings = settings or await load_user_settings(db, uid)
    book = PolicyBook(settings.audio_preferences, settings.viewing_rules)
    if book.types:
        book.media_types = dict((await db.execute(select(Show.id, Show.media_type).where(
            Show.user_id == uid, Show.media_type.in_(book.types)))).all())
    bindings = await db.execute(
        select(ReviewProfile, Show.id, ScanLocation.path)
        .join_from(ReviewProfile, ProfileAssignment, ProfileAssignment.profile_id == ReviewProfile.id)
        .outerjoin(Show, and_(Show.id == ProfileAssignment.show_id, Show.user_id == uid))
        .outerjoin(ScanLocation, and_(ScanLocation.id == ProfileAssignment.location_id, ScanLocation.user_id == uid))
        .where(ReviewProfile.user_id == uid))
    for profile, show_id, path in bindings:
        if show_id is None and path is None:
            continue
        rules = ProfileRules.model_validate(profile.rules)
        if show_id:
            book.shows[show_id] = profile_engine(rules, "title", profile.id)
        else:
            book.folders[Path(path)] = profile_engine(rules, "folder", profile.id)
    return book
