"""`fixcrew doctor` and `fixcrew init` against a GitHub that is kept in memory."""

import base64
import shutil
import subprocess
from pathlib import Path
from urllib.parse import unquote

import httpx
import pytest
import yaml
from test_chat import SHOP

from fixcrew import cli
from fixcrew.config import ConfigError, parse_settings
from fixcrew.doctor import (
    WORKFLOW_PATH,
    examine,
    fingerprint,
    indexes,
    inspect,
    report,
    workflow_for,
    workflow_kind,
    workflow_template,
)
from fixcrew.gh import Gh, GhError, NotReady, find_github_repo
from fixcrew.installer import Installer, Stopped, allow_private, check_key, clean_key
from fixcrew.language import Texts

EXAMPLE = Path(__file__).parent.parent / "examples/workflow/fixcrew.yml"
WRONG_PLACE = ".github/workflows/.github/workflows/fixcrew.yml"
KEY = "nvapi-secret-value"
ENGLISH, TURKISH = Texts(False), Texts(True)
OLD = """on:
  pull_request_target:
    types: [labeled]
"""


class FakeGh:
    """Answers like GitHub. `denied` holds the parts of addresses that give a 403."""

    def __init__(self, **changes):
        self.repo = "me/shop"
        self.info = {
            "full_name": "me/shop", "default_branch": "main", "private": False, "archived": False,
            "has_issues": True, "permissions": {"push": True, "admin": True}, **changes,
        }  # fmt: skip
        self.files = {"shop/cart.py": "x = 1\n", "requirements.txt": "pytest\n"}
        self.labels, self.secrets = set(), {}
        self.permissions = {
            "default_workflow_permissions": "read",
            "can_approve_pull_request_reviews": False,
        }
        self.actions = {"enabled": True, "allowed_actions": "all"}
        self.selected = {}
        self.pulls, self.trees, self.branches, self.runs = [], {}, {}, []
        self.state = "active"
        self.denied, self.login = set(), {"repo", "workflow"}
        self.changes = []

    def scopes(self):
        return self.login

    def set_secret(self, name, value):
        if "secrets" in self.denied:
            raise GhError("denied", 403)
        self.secrets[name] = value
        self.changes.append(name)

    def ready(self):
        self.files[WORKFLOW_PATH] = workflow_template()
        self.labels = {"ai-fix"}
        self.secrets = {"NVIDIA_API_KEY": "a", "GEMINI_API_KEY": "b"}
        self.permissions["can_approve_pull_request_reviews"] = True
        return self

    def call(self, method, path, data=None):
        if any(part in path for part in self.denied):
            raise GhError("Must have admin rights (HTTP 403)", 403)
        if method != "GET":
            self.changes.append(f"{method} {path}")
        path, _, query = path.partition("?")
        answer = self._answer(method, path, query, data)
        if answer is None:
            raise GhError("Not Found (HTTP 404)", 404)
        return answer

    def _answer(self, method, path, query, data):
        if path == "":
            return self.info
        if path == "/git/trees/HEAD":
            return {"tree": [{"path": name, "type": "blob"} for name in self.files]}
        if path.startswith("/contents/"):
            ref = unquote(query.removeprefix("ref=")) if query else ""
            files = self.branches[ref] if ref else self.files
            text = files.get(path.removeprefix("/contents/"))
            return text and {"content": base64.encodebytes(text.encode()).decode()}
        if path == "/actions/permissions/workflow":
            if method == "PUT":
                self.permissions |= data
            return self.permissions
        if path == "/actions/permissions":
            return self.actions
        if path == "/actions/permissions/selected-actions":
            return self.selected
        if path == "/actions/secrets":
            return {"secrets": [{"name": name} for name in self.secrets]}
        if path == "/labels":
            self.labels.add(data["name"])
            return {}
        if path.startswith("/labels/"):
            return {} if path.removeprefix("/labels/") in self.labels else None
        if path.endswith("/runs"):
            return {"workflow_runs": self.runs}
        if path.startswith("/actions/workflows/"):
            return {"state": self.state}
        if path == "/commits/HEAD":
            return {"sha": "head", "commit": {"tree": {"sha": "base"}}}
        if path == "/git/trees":
            assert data["base_tree"] == "base"
            self.new_files = dict(self.files)
            for entry in data["tree"]:
                if "sha" in entry:
                    del self.new_files[entry["path"]]
                else:
                    self.new_files[entry["path"]] = entry["content"]
            return {"sha": "tree"}
        if path == "/git/commits":
            assert data["parents"] == ["head"]
            return {"sha": "abcdef1234"}
        if path == "/git/refs":
            self.branches[data["ref"].removeprefix("refs/heads/")] = self.new_files
            return {}
        if method == "DELETE" and path.startswith("/git/refs/heads/"):
            del self.branches[path.removeprefix("/git/refs/heads/")]
            return {}
        if path == "/pulls" and method == "POST":
            assert data["base"] == self.info["default_branch"]
            pull = {
                "html_url": f"https://github.com/me/shop/pull/{len(self.pulls) + 1}",
                "head": {"ref": data["head"], "repo": {"full_name": "me/shop"}},
            }
            self.pulls.append(pull)
            return pull
        return self.pulls if path == "/pulls" else None


class FakeConsole:
    """`answers` are used for the questions in order, then everything gets a yes."""

    def __init__(self, *answers, secrets=()):
        self.answers, self.secrets, self.text = list(answers), list(secrets), ""

    def say(self, text=""):
        self.text += text + "\n"

    def agree(self, question):
        self.say(question)
        return self.answers.pop(0) if self.answers else True

    def secret(self, question):
        return self.secrets.pop(0) if self.secrets else ""


@pytest.fixture
def folder(tmp_path):
    shutil.copytree(SHOP, tmp_path / "shop")
    return tmp_path / "shop"


@pytest.fixture
def init(folder):
    def run(gh, console, *, keys=None, state="works", t=ENGLISH):
        installer = Installer(
            gh, folder, t, console, local_keys=keys, try_key=lambda name, key: state
        )
        return installer.run(), installer

    return run


@pytest.fixture
def check(folder):
    def run(gh, t=ENGLISH):
        checks = examine(inspect(gh), folder, t)
        assert not gh.changes  # The doctor only looks.
        return {item.text: item for item in checks if item.status != "ok"}, report(checks, t)

    return run


def test_the_example_is_the_file_that_init_installs():
    assert EXAMPLE.read_text() == workflow_template()


def test_kinds_of_workflow_files():
    template = workflow_template()
    assert workflow_kind(None) == "missing"
    assert workflow_kind(template.replace("\n", "  \r\n") + "\n\n") == "current"
    assert workflow_kind(template.replace("fixcrew@main", "fixcrew@v1")) == "current"
    assert workflow_kind(template + "# mine") == "changed"


@pytest.mark.parametrize("branch", ["main", "master", "develop", "release/2.x"])
def test_workflow_names_the_default_branch(branch):
    text = workflow_for(branch)
    assert indexes(text, branch) and workflow_kind(text) == "current"
    assert branch in yaml.safe_load(text)[True]["push"]["branches"]  # YAML reads "on" as true.
    assert (text == workflow_template()) == (branch in ("main", "master"))


def test_doctor_notices_that_the_branch_is_not_indexed(check):
    gh = FakeGh().ready()
    gh.files[WORKFLOW_PATH] = workflow_for("develop")
    _, text = check(gh)
    assert "does not name `main`" in text


def test_every_published_workflow_is_known():
    """If this fails, add the printed fingerprint of the previous file to OLD_WORKFLOWS."""
    root = EXAMPLE.parent.parent.parent
    log = subprocess.run(
        ["git", "log", "--format=%H", "--", "examples/workflow/fixcrew.yml"],
        cwd=root, capture_output=True, text=True,
    )  # fmt: skip
    for commit in log.stdout.split():
        old = subprocess.run(
            ["git", "show", f"{commit}:examples/workflow/fixcrew.yml"],
            cwd=root, capture_output=True, text=True,
        ).stdout  # fmt: skip
        assert workflow_kind(old) in ("current", "outdated"), fingerprint(old)


def test_doctor_is_happy_with_a_finished_setup(check):
    found, text = check(FakeGh().ready())
    assert not found and "ready to use" in text


def test_doctor_finds_everything_that_is_missing(check):
    found, text = check(FakeGh(), TURKISH)
    assert len(found) == 5 and "4 sorun var" in text
    assert all(item.solution for item in found.values())


def test_doctor_finds_a_file_in_the_wrong_folder(check):
    gh = FakeGh().ready()
    gh.files[WRONG_PLACE] = gh.files.pop(WORKFLOW_PATH)
    found, _ = check(gh)
    ((text, item),) = found.items()
    assert WRONG_PLACE in text and item.status == "problem"


def test_doctor_waits_for_the_setup_to_be_merged(check):
    gh = FakeGh().ready()
    text = gh.files.pop(WORKFLOW_PATH)
    gh.branches["fixcrew/setup-1"] = {WORKFLOW_PATH: text}
    head = {"ref": "fixcrew/setup-1", "repo": {"full_name": "me/shop"}}
    gh.pulls = [{"html_url": "https://pull/1", "head": head}]
    found, text = check(gh)
    ((_, item),) = found.items()
    assert item.status == "waiting" and "https://pull/1" in item.solution
    assert "after you merge" in text and "missing" not in text
    head["repo"] = {"full_name": "stranger/shop"}
    assert next(iter(check(gh)[0].values())).status == "problem"


def test_doctor_accepts_another_file_name(check):
    gh = FakeGh().ready()
    gh.files[".github/workflows/bot.yaml"] = gh.files.pop(WORKFLOW_PATH)
    assert not check(gh)[0]


@pytest.mark.parametrize(
    ("change", "words"),
    [
        (lambda gh: gh.info.update(has_issues=False), "Issues are off"),
        (lambda gh: gh.info.update(archived=True), "archived"),
        (lambda gh: gh.info.update(private=True), "private"),
        (lambda gh: gh.actions.update(enabled=False), "does not allow FixCrew"),
        (lambda gh: gh.actions.update(allowed_actions="selected"), "does not allow FixCrew"),
        (lambda gh: setattr(gh, "state", "disabled_manually"), "turned off"),
        (lambda gh: gh.files.update({".fixcrew.yml": "max_filez: 3"}), "max_filez"),
        (lambda gh: gh.files.update({".fixcrew.yml": "require_plan_approval: true"}), "approved"),
    ],
)
def test_doctor_explains_problems_that_stop_fixcrew(check, change, words):
    gh = FakeGh().ready()
    change(gh)
    found, _ = check(gh)
    ((text, item),) = found.items()
    assert words in text and item.status == "problem" and item.solution


def test_doctor_understands_a_list_of_allowed_actions(check):
    gh = FakeGh().ready()
    gh.actions["allowed_actions"] = "selected"
    gh.selected = {"github_owned_allowed": True, "patterns_allowed": ["esmaesss/fixcrew@*"]}
    assert not check(gh)[0]


def test_doctor_reports_the_last_real_run(check):
    gh = FakeGh().ready()
    failed = {"conclusion": "startup_failure", "html_url": "https://run/1"}
    skipped = {"conclusion": "skipped", "html_url": "https://run/2"}
    gh.runs = [skipped, failed]
    found, _ = check(gh)
    assert "https://run/1" in found["The last FixCrew run failed."].solution
    gh.runs = [{"conclusion": "success", "html_url": ""}, failed]
    assert not check(gh)[0]


def test_doctor_says_when_it_may_not_look(check):
    gh = FakeGh().ready()
    gh.denied = {"/actions/permissions", "/actions/secrets"}
    found, _ = check(gh)
    assert {item.status for item in found.values()} == {"unknown"} and len(found) == 3


def test_doctor_knows_unsupported_repos(check, folder):
    for name in ("requirements.txt", "package.json"):
        (folder / name).unlink(missing_ok=True)
    gh = FakeGh().ready()
    del gh.files["shop/cart.py"]
    found, _ = check(gh)
    assert any("No supported test tool" in text for text in found)


def test_init_does_everything_and_can_be_repeated(init):
    gh = FakeGh()
    console = FakeConsole(secrets=[f'NVIDIA_API_KEY="{KEY}"', "gemini-key"])
    url, installer = init(gh, console)
    assert url.endswith("/pull/1") and not installer.left
    assert gh.secrets == {"NVIDIA_API_KEY": KEY, "GEMINI_API_KEY": "gemini-key"}
    assert gh.labels == {"ai-fix"}
    assert gh.permissions == {
        "default_workflow_permissions": "read",
        "can_approve_pull_request_reviews": True,
    }
    (files,) = gh.branches.values()
    assert files[WORKFLOW_PATH] == workflow_template() and "shop/cart.py" in files
    assert WORKFLOW_PATH not in gh.files  # Only the pull request has it.
    assert KEY not in console.text and "merge it" in console.text

    gh.changes.clear()
    console = FakeConsole()
    assert init(gh, console)[0] == url and not gh.changes  # The same request again.
    assert "Go on?" not in console.text and "merge it" in console.text

    gh.files = files
    console = FakeConsole()
    assert init(gh, console)[0] == "" and not gh.changes
    assert "already set up" in console.text


def test_no_changes_nothing(init):
    gh = FakeGh()
    with pytest.raises(Stopped, match="Nothing was changed"):
        init(gh, FakeConsole(False))
    assert not gh.changes


def test_init_moves_a_file_from_the_wrong_folder(init):
    gh = FakeGh().ready()
    gh.files[WRONG_PLACE] = gh.files.pop(WORKFLOW_PATH)
    init(gh, FakeConsole())
    (files,) = gh.branches.values()
    assert WORKFLOW_PATH in files and WRONG_PLACE not in files

    gh = FakeGh().ready()
    gh.files[WRONG_PLACE] = "# my own notes"
    _, installer = init(gh, FakeConsole())
    assert not gh.branches and WRONG_PLACE in installer.left[0]


def test_init_updates_an_old_file(init, monkeypatch):
    monkeypatch.setattr("fixcrew.doctor.OLD_WORKFLOWS", frozenset({fingerprint(OLD)}))
    gh = FakeGh().ready()
    gh.files[WORKFLOW_PATH] = OLD
    init(gh, FakeConsole())
    assert next(iter(gh.branches.values()))[WORKFLOW_PATH] == workflow_template()


def test_init_asks_before_it_replaces_a_changed_file(init):
    gh = FakeGh().ready()
    gh.files[WORKFLOW_PATH] = workflow_template().replace("minutes: 60", "minutes: 90")
    console = FakeConsole(False)
    init(gh, console)
    assert "-    timeout-minutes: 90" in console.text and not gh.changes
    init(gh, FakeConsole(True, True))
    assert next(iter(gh.branches.values()))[WORKFLOW_PATH] == workflow_template()


def test_private_repos_need_a_clear_yes(init):
    gh = FakeGh(private=True).ready()
    gh.files[".fixcrew.yml"] = "# ours\nmax_files: 3\nallow_private: false  # not yet\n"
    with pytest.raises(Stopped):
        init(gh, FakeConsole(False))
    assert not gh.changes
    console = FakeConsole()
    init(gh, console)
    assert "NVIDIA and Google" in console.text
    text = next(iter(gh.branches.values()))[".fixcrew.yml"]
    assert text == "# ours\nmax_files: 3\nallow_private: true  # not yet\n"


def test_adding_the_private_setting():
    assert allow_private(None) == "allow_private: true\n"
    assert parse_settings(allow_private("max_files: 3")).max_files == 3
    with pytest.raises(ConfigError):
        allow_private("{max_files: 3}")


def test_wrong_keys_are_not_saved(init):
    gh = FakeGh().ready()
    gh.secrets = {}
    console = FakeConsole(secrets=["a", "b", "c", "nvapi-x", ""])
    _, installer = init(gh, console, state="refused")
    assert not gh.secrets and console.text.count("was refused") == 3
    assert "is an NVIDIA key" in console.text
    assert len(installer.left) == 1 and "NVIDIA_API_KEY" in installer.left[0]


def test_an_untested_key_is_only_saved_after_a_yes(init):
    gh = FakeGh().ready()
    del gh.secrets["NVIDIA_API_KEY"]
    init(gh, FakeConsole(True, False, secrets=[KEY]), state="unknown")
    assert "NVIDIA_API_KEY" not in gh.secrets
    init(gh, FakeConsole(True, True, secrets=[KEY]), state="unknown")
    assert gh.secrets["NVIDIA_API_KEY"] == KEY


def test_keys_of_this_computer_are_offered(init):
    gh = FakeGh().ready()
    del gh.secrets["NVIDIA_API_KEY"]
    console = FakeConsole()
    init(gh, console, keys={"NVIDIA_API_KEY": KEY})
    assert gh.secrets["NVIDIA_API_KEY"] == KEY and KEY not in console.text


def test_what_is_not_allowed_becomes_a_list_for_the_owner(init):
    gh = FakeGh()
    gh.denied = {"/actions/permissions", "/actions/secrets", "secrets"}
    url, installer = init(gh, FakeConsole())
    assert url and gh.labels == {"ai-fix"}
    assert len(installer.left) == 2
    assert all("https://github.com/me/shop/settings" in line for line in installer.left)


def test_unreadable_secrets_are_never_overwritten(init):
    gh = FakeGh().ready()
    gh.denied = {"/actions/secrets"}
    init(gh, FakeConsole(secrets=[KEY]))
    assert gh.secrets["NVIDIA_API_KEY"] == "a"


def test_init_stops_where_it_cannot_help(init):
    for gh, words in (
        (FakeGh(archived=True), "archived"),
        (FakeGh(permissions={"push": False}), "cannot write"),
    ):
        with pytest.raises(Stopped, match=words):
            init(gh, FakeConsole())
        assert not gh.changes
    gh = FakeGh()
    gh.files = {}
    with pytest.raises(Stopped, match="git push"):
        init(gh, FakeConsole())


def test_a_login_without_the_workflow_right_is_explained(init):
    gh = FakeGh().ready()
    del gh.files[WORKFLOW_PATH]
    gh.login = {"repo"}
    console = FakeConsole()
    _, installer = init(gh, console)
    assert "gh auth refresh" in console.text and installer.left and not gh.changes


def test_no_branch_is_left_behind_without_a_pull_request(init):
    gh = FakeGh().ready()
    del gh.files[WORKFLOW_PATH]
    call = gh.call

    def broken(method, path, data=None):
        if (method, path) == ("POST", "/pulls"):
            raise GhError("Server error (HTTP 502)", 502)
        return call(method, path, data)

    gh.call = broken
    _, installer = init(gh, FakeConsole())
    assert not gh.branches and installer.left


@pytest.mark.parametrize(
    ("name", "status", "state"),
    [
        ("NVIDIA_API_KEY", 200, "works"),
        ("NVIDIA_API_KEY", 429, "works"),
        ("NVIDIA_API_KEY", 403, "refused"),
        ("NVIDIA_API_KEY", 400, "unknown"),
        ("NVIDIA_API_KEY", 504, "unknown"),
        ("GEMINI_API_KEY", 200, "works"),
        ("GEMINI_API_KEY", 400, "refused"),
    ],
)
def test_keys_are_tried(name, status, state):
    def answer(request):
        assert "key-1" not in str(request.url)
        assert request.headers["Authorization"] == "Bearer key-1"
        return httpx.Response(status, json={})

    assert check_key(name, "key-1", transport=httpx.MockTransport(answer)) == state
    assert check_key(name, "two words") == "refused"


def test_copied_lines_are_cleaned():
    for text in (KEY, f" {KEY}\n", f"NVIDIA_API_KEY={KEY}", f"export NVIDIA_API_KEY='{KEY}'"):
        assert clean_key("NVIDIA_API_KEY", text) == KEY


@pytest.mark.parametrize(
    ("url", "repo"),
    [
        ("https://github.com/me/shop.git", "me/shop"),
        ("https://github.com/me/my.shop", "me/my.shop"),
        ("https://user:token@github.com/me/shop", "me/shop"),
        ("git@github.com:me/shop.git", "me/shop"),
        ("ssh://git@github.com/me/shop.git", "me/shop"),
        ("https://gitlab.com/me/shop.git", None),
        ("https://github.com.evil.org/me/shop.git", None),
    ],
)
def test_the_repo_is_found_from_git(tmp_path, url, repo):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "remote", "add", "origin", url], check=True)
    assert find_github_repo(tmp_path) == repo


def fake_program(folder, monkeypatch, script):
    program = folder / "gh"
    program.write_text(f"#!/bin/sh\n{script}\n")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder), prepend=":")


def test_secrets_are_not_visible_to_other_programs(tmp_path, monkeypatch):
    fake_program(tmp_path, monkeypatch, f'echo "$@" > {tmp_path}/args; cat > {tmp_path}/input')
    Gh("me/shop").set_secret("NVIDIA_API_KEY", KEY)
    assert KEY not in (tmp_path / "args").read_text()
    assert (tmp_path / "input").read_text() == KEY


def test_errors_of_gh(tmp_path, monkeypatch):
    fake_program(tmp_path, monkeypatch, 'echo "gh: Not Found (HTTP 404)" >&2; exit 1')
    with pytest.raises(GhError) as error:
        Gh("me/shop").call("GET", "")
    assert error.value.status == 404
    fake_program(tmp_path, monkeypatch, 'echo "To get started, run: gh auth login" >&2; exit 4')
    with pytest.raises(NotReady):
        Gh("me/shop").call("GET", "")
    monkeypatch.setenv("PATH", "")
    with pytest.raises(NotReady):
        Gh("me/shop").call("GET", "")


def test_commands_answer_without_a_github_repo(tmp_path, capsys):
    assert cli.main(["doctor", "--repo", str(tmp_path), "--lang", "tr"]) == 1
    assert "GitHub reposuna bağlı değil" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("chosen", "variables", "turkish"),
    [
        (None, {"LANG": "tr_TR.UTF-8"}, True),
        (None, {"LANG": "C.UTF-8"}, False),
        ("tr", {"LANG": "C.UTF-8"}, True),
        ("en", {"LANG": "tr_TR.UTF-8"}, False),
        (None, {"LANG": "tr_TR", "LC_ALL": "en_US"}, False),
    ],
)
def test_language_of_the_computer(monkeypatch, chosen, variables, turkish):
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(name, raising=False)
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    assert cli.speaks_turkish(chosen) is turkish
