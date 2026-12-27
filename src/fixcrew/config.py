"""Load and validate the `.fixcrew.yml` settings file."""

from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

CONFIG_FILE = ".fixcrew.yml"

PositiveInt = Annotated[int, Field(ge=1)]


class ConfigError(Exception):
    """The settings file is missing something or contains an invalid value."""


class Settings(BaseModel):
    # strict: `max_files: "5"` or `true` is an error instead of being guessed.
    # forbid: a misspelled setting is an error instead of being silently ignored.
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    allow_private: bool = False
    require_plan_approval: bool = False
    max_attempts: PositiveInt | Literal["unlimited"] = 3
    max_tokens_per_run: PositiveInt = 500_000
    max_minutes_per_run: PositiveInt = 30
    max_fixes_per_day: PositiveInt = 10
    max_fix_questions_per_day: PositiveInt = 50  # Runs of /fix that end with a question.
    max_questions_per_day: PositiveInt = 30
    max_questions_per_user_per_day: PositiveInt = 5
    ask_permission: Literal["read", "write"] = "read"
    unproven_fix: Literal["report", "draft_pr"] = "report"
    max_files: PositiveInt = 5
    max_changed_lines: PositiveInt = 200
    protected_paths: list[Annotated[str, Field(min_length=1)]] = []
    test_runner: Literal["auto", "pytest", "jest", "vitest"] = "auto"
    # Other models per role, best first. For example: {expert: [gemini/gemini-4-hydrogen]}
    models: dict[
        Literal["detective", "planner", "coder", "critic", "chat", "expert"],
        Annotated[list[Annotated[str, Field(pattern=r"^(nvidia|gemini)/.+")]], Field(min_length=1)],
    ] = {}


def load_settings(repo_root: Path) -> Settings:
    """Return the repo's settings, or the defaults if it has no settings file."""
    path = repo_root / CONFIG_FILE
    if not path.exists():
        return Settings()
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigError(f"Cannot read {CONFIG_FILE}: {error}") from error
    return parse_settings(text)


def parse_settings(text: str) -> Settings:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise ConfigError(f"Cannot read {CONFIG_FILE}: {error}") from error
    if data is None:
        return Settings()
    if not isinstance(data, dict):
        raise ConfigError(f"{CONFIG_FILE} must contain 'setting: value' lines")
    try:
        return Settings.model_validate(data)
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
            for item in error.errors()
        )
        raise ConfigError(f"Invalid {CONFIG_FILE}: {problems}") from error
