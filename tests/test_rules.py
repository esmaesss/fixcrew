import pytest

from fixcrew.config import Settings
from fixcrew.models import FileChange
from fixcrew.rules import check_patch


def change(path, status="modified", added=1, deleted=0, old_path=None):
    return FileChange(
        path=path, status=status, lines_added=added, lines_deleted=deleted, old_path=old_path
    )


def test_normal_fix_with_new_test_is_allowed():
    patch = [change("src/cart.py"), change("tests/test_cart_bug.py", "added", 20)]
    assert check_patch(patch, Settings()) == []


def test_empty_patch_is_rejected():
    assert check_patch([], Settings())


def test_file_limit():
    patch = [change(f"src/{n}.py") for n in range(6)]
    assert check_patch(patch[:5], Settings()) == []
    assert check_patch(patch, Settings())


def test_line_limit_counts_added_and_deleted():
    assert check_patch([change("a.py", added=100, deleted=100)], Settings()) == []
    assert check_patch([change("a.py", added=100, deleted=101)], Settings())


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/ci.yml",
        ".GitHub/workflows/ci.yml",
        ".fixcrew.yml",
        ".env",
        "app/.env.local",
        "certs/server.KEY",
        "../outside.py",
        "/etc/passwd",
        "src/../.github/x.yml",
        "./.github/x.yml",
        "src\\cart.py",
        "conftest.py",
        "pyproject.toml",
    ],
)
@pytest.mark.parametrize("status", ["added", "modified", "deleted"])
def test_forbidden_paths(path, status):
    assert check_patch([change(path, status)], Settings())


@pytest.mark.parametrize("path", ["tests/helpers.py", "src/test_cart.py", "src/cart_test.py"])
@pytest.mark.parametrize("status", ["modified", "deleted"])
def test_existing_tests_are_locked(path, status):
    assert check_patch([change(path, status)], Settings())


def test_rename_cannot_move_a_test_or_protected_file_away():
    for old in ("tests/test_cart.py", ".github/workflows/ci.yml"):
        assert check_patch([change("src/x.py", "renamed", old_path=old)], Settings())


@pytest.mark.parametrize(
    "pattern, path",
    [
        ("infra/", "infra/db/main.py"),
        ("*.sql", "db/schema.sql"),
        ("src/core/*.py", "src/core/pay.py"),
    ],
)
def test_user_protected_paths(pattern, path):
    assert check_patch([change(path)], Settings()) == []
    assert check_patch([change(path)], Settings(protected_paths=[pattern]))


def test_names_that_only_look_like_tests_are_allowed():
    patch = [change("src/contest.py"), change("src/latest/environment.py")]
    assert check_patch(patch, Settings()) == []
