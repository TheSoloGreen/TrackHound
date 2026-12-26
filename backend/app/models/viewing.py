"""Language and playback rules shared by accounts, media types and assignments."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.core.analyzer import normalize_language


class ProfileRules(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=64)
    required_audio: list[str] = Field(default_factory=list, max_length=20)
    audio_match: Literal["all", "any"] = "all"
    follow_audio: list[str] = Field(default_factory=list, max_length=20)
    follow_subtitles: list[str] = Field(default_factory=list, max_length=20)
    required_subtitles: list[str] = Field(default_factory=list, max_length=20)
    keep_languages: list[str] = Field(default_factory=lambda: ["en", "und"], max_length=50)
    default_language: str | None = None
    check_default: bool = True
    default_info: bool = False
    quality_info: bool = False
    supplemental: Literal["off", "info", "review"] = "off"
    commentary: Literal["keep", "review", "by_language"] = "by_language"
    preferred_codecs: list[Annotated[str, Field(min_length=1, max_length=50)]] = Field(default_factory=list, max_length=20)
    min_channels: int | None = Field(None, ge=1, le=64)

    @field_validator("required_audio", "required_subtitles", "keep_languages", "follow_audio", "follow_subtitles")
    @classmethod
    def languages(cls, values, info):
        result = []
        for value in values:
            code = normalize_language(value)
            if not code and not (value.casefold() == "und" and info.field_name == "keep_languages"):
                raise ValueError("Enter supported language codes such as en, ja or fr.")
            result.append(code or "und")
        if info.field_name == "keep_languages":
            result.append("und")
            if len(set(result)) > 50:
                raise ValueError("Keep at most 49 languages plus unknown audio (und).")
        return list(dict.fromkeys(result))

    @field_validator("default_language")
    @classmethod
    def default(cls, value):
        if not value:
            return None
        code = normalize_language(value)
        if not code:
            raise ValueError("Choose a supported default language.")
        return code

    @model_validator(mode="after")
    def separate_preferences(self):
        if set(self.follow_audio).intersection(self.required_audio):
            raise ValueError("Choose either required or optional for each audio language.")
        if set(self.follow_subtitles).intersection(self.required_subtitles):
            raise ValueError("Choose either required or optional for each subtitle language.")
        return self


class ViewingRules(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account: ProfileRules
    movie: ProfileRules | None = None
    tv: ProfileRules | None = None
    anime: ProfileRules | None = None
