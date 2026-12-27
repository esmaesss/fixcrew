import pytest

from fixcrew.cli import main
from fixcrew.config import CONFIG_FILE, ConfigError, Settings, load_settings


def write(tmp_path, text):
    (tmp_path / CONFIG_FILE).write_text(text, encoding="utf-8")
    return tmp_path


def test_defaults_match_the_srs(tmp_path):
    assert load_settings(tmp_path).model_dump() == {
        "allow_private": False,
        "require_plan_approval": False,
        "max_attempts": 3,
        "max_tokens_per_run": 500_000,
        "max_minutes_per_run": 30,
        "max_fixes_per_day": 10,
        "max_fix_questions_per_day": 50,
        "max_questions_per_day": 30,
        "max_questions_per_user_per_day": 5,
        "ask_permission": "read",
        "unproven_fix": "report",
        "max_files": 5,
        "max_changed_lines": 200,
        "protected_paths": [],
        "test_runner": "auto",
        "models": {},
    }


def test_empty_file_means_defaults(tmp_path):
    assert load_settings(write(tmp_path, "")) == Settings()


@pytest.mark.parametrize("value, expected", [("8", 8), ("unlimited", "unlimited")])
def test_attempts_can_be_raised(tmp_path, value, expected):
    assert load_settings(write(tmp_path, f"max_attempts: {value}")).max_attempts == expected


@pytest.mark.parametrize(
    "text",
    [
        "max_atempts: 4",
        "max_attempts: 0",
        "max_attempts: forever",
        "max_files: true",
        "max_tokens_per_run: unlimited",
        "allow_private: 'yes'",
        "ask_permission: admin",
        "unproven_fix: merge",
        "protected_paths: ['']",
        "- just\n- a list",
        "broken: [",
    ],
)
def test_bad_settings_are_rejected(tmp_path, text):
    with pytest.raises(ConfigError):
        load_settings(write(tmp_path, text))


def test_cli_shows_settings(tmp_path, capsys):
    assert main(["config", "--repo", str(write(tmp_path, "max_files: 2"))]) == 0
    assert "max_files: 2" in capsys.readouterr().out


def test_cli_reports_bad_settings(tmp_path, capsys):
    assert main(["config", "--repo", str(write(tmp_path, "max_files: 0"))]) == 1
    assert "max_files" in capsys.readouterr().err
