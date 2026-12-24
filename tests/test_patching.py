import pytest

from fixcrew.models import FileEdit
from fixcrew.patching import PatchError, apply_edits, describe_edits


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.py").write_bytes(b"one\ntwo\nthree\n")
    (tmp_path / "secret.txt").write_text("secret")
    return root


def edit(path, text):
    return FileEdit(path=path, new_text=text)


def test_status_and_line_counts_come_from_the_disk(repo):
    (repo / "src" / "b.py").write_text("x\ny\n")
    edits = [
        edit("src/a.py", "one\n2\nthree\nfour\n"),
        edit("src/new.py", "n\n"),
        edit("src/b.py", None),
    ]
    assert [
        (c.path, c.status, c.lines_added, c.lines_deleted) for c in describe_edits(repo, edits)
    ] == [
        ("src/a.py", "modified", 2, 1),
        ("src/new.py", "added", 1, 0),
        ("src/b.py", "deleted", 0, 2),
    ]


def test_lines_that_look_like_diff_headers_are_counted(repo):
    (change,) = describe_edits(repo, [edit("src/new.py", "++ a\n-- b\n+++ c\n")])
    assert change.lines_added == 3


def test_line_ending_changes_are_counted(repo):
    (change,) = describe_edits(repo, [edit("src/a.py", "one\r\ntwo\r\nthree\r\n")])
    assert (change.lines_added, change.lines_deleted) == (3, 3)


def test_unchanged_files_are_left_out(repo):
    assert describe_edits(repo, [edit("src/a.py", "one\ntwo\nthree\n")]) == []


@pytest.mark.parametrize(
    "edits",
    [
        [edit("../secret.txt", "x")],
        [edit("/etc/passwd", "x")],
        [edit("src", "x")],
        [edit("src/a.py/b.py", "x")],
        [edit("src/missing.py", None)],
        [edit("src/a.py", "x"), edit("src/A.py", "y")],
        [edit("a\0b", "x")],
    ],
)
def test_unsafe_edits_change_nothing(repo, edits):
    with pytest.raises(PatchError):
        apply_edits(repo, [edit("src/first.py", "x"), *edits])
    assert not (repo / "src" / "first.py").exists()


@pytest.mark.parametrize("path", ["link.txt", "folder/secret.txt"])
def test_symlinks_cannot_lead_outside(repo, path):
    (repo / "link.txt").symlink_to(repo.parent / "secret.txt")
    (repo / "folder").symlink_to(repo.parent)
    with pytest.raises(PatchError):
        apply_edits(repo, [edit(path, "x")])
    assert (repo.parent / "secret.txt").read_text() == "secret"


def test_binary_files_are_refused(repo):
    (repo / "image.png").write_bytes(b"\xff\xd8\x00")
    with pytest.raises(PatchError):
        describe_edits(repo, [edit("image.png", "x")])


def test_apply(repo):
    apply_edits(repo, [edit("src/a.py", None), edit("src/deep/b.py", "x\r\n")])
    assert not (repo / "src" / "a.py").exists()
    assert (repo / "src" / "deep" / "b.py").read_bytes() == b"x\r\n"
