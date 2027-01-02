"""`fixcrew doctor`: check the setup of a GitHub repo. It only reads and never changes anything."""

import base64
import hashlib
import json
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from importlib import resources
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from fixcrew.config import CONFIG_FILE, ConfigError, Settings, parse_settings
from fixcrew.gh import Gh, GhError, NotReady
from fixcrew.language import Texts
from fixcrew.ports import ServiceError
from fixcrew.runners import choose_runner

ACTION = "esmaesss/fixcrew"
FOLDER = ".github/workflows/"
WORKFLOW_PATH = f"{FOLDER}fixcrew.yml"
SETUP_BRANCH = "fixcrew/setup"  # The branches of `fixcrew init` start with this.
LABELS = {"ai-fix": "1f883d", "ai-fix-approved": "0969da"}
KEYS = ("NVIDIA_API_KEY", "GEMINI_API_KEY")
# Fingerprints of the files we published before, to tell "old" from "changed by the user".
OLD_WORKFLOWS: frozenset[str] = frozenset(
    {
        "4d2d8988f0d97d11",
        "62943d9f6525670f",
        "9531c653c0faef75",
        "a37895eff60a4462",
        "5bed999093debffd",
        "4c1656e1104fb0cb",
    }
)
BRANCHES = re.compile(r"^([ \t]+branches:).*$", re.M)
FAILED = {"failure", "startup_failure", "timed_out"}

WorkflowKind = Literal["missing", "current", "outdated", "changed"]


def workflow_template() -> str:
    return (resources.files("fixcrew") / "templates" / "fixcrew.yml").read_text("utf-8")


def workflow_for(branch: str) -> str:
    """Our workflow file for a repo with this default branch."""
    text = workflow_template()
    return text if indexes(text, branch) else BRANCHES.sub(rf"\1 {json.dumps([branch])}", text)


def indexes(text: str, branch: str) -> bool:
    """Whether a push to this branch updates the index."""
    line = BRANCHES.search(text)
    return bool(line) and branch in re.findall(r"[^\s\[\],\"']+", line[0].split(":", 1)[1])


def fingerprint(text: str) -> str:
    """Equal for files that differ only in line ends, the version or the branch to index."""
    text = BRANCHES.sub(r"\1", text)
    text = re.sub(rf"(uses:\s*{ACTION})@\S+", r"\1", text)
    lines = "\n".join(line.rstrip() for line in text.strip().splitlines())
    return hashlib.sha256(lines.encode()).hexdigest()[:16]


def workflow_kind(text: str | None) -> WorkflowKind:
    if text is None:
        return "missing"
    mark = fingerprint(text)
    if mark == fingerprint(workflow_template()):
        return "current"
    return "outdated" if mark in OLD_WORKFLOWS else "changed"


@dataclass
class Facts:
    """What GitHub says about the repo. None means: we are not allowed to see it."""

    name: str
    branch: str = "main"
    private: bool = False
    archived: bool = False
    has_issues: bool = True
    can_push: bool = True
    files: list[str] = field(default_factory=list)
    workflow_path: str = WORKFLOW_PATH
    workflow: str | None = None
    misplaced: dict[str, str] = field(default_factory=dict)
    workflow_state: str | None = None
    settings_text: str | None = None
    actions_allowed: bool | None = None
    pull_requests_allowed: bool | None = None
    token_default: str | None = None
    labels: set[str] = field(default_factory=set)
    secrets: set[str] | None = None
    last_run: dict[str, Any] | None = None
    setup_pull: str = ""  # An open pull request that adds the right workflow file.

    @property
    def url(self) -> str:
        return f"https://github.com/{self.name}"

    def settings(self) -> Settings:
        return parse_settings(self.settings_text or "")


def read_file(gh: Gh, path: str, ref: str = "") -> str:
    """Without `ref` the file comes from the default branch."""
    data = gh.call(
        "GET", f"/contents/{quote(path)}" + (f"?ref={quote(ref, safe='')}" if ref else "")
    )
    return base64.b64decode(data["content"]).decode("utf-8", errors="replace")


def _optional(action: Callable[[], Any]) -> Any:
    """The answer, or None if it does not exist or we may not see it."""
    try:
        return action()
    except NotReady:
        raise
    except GhError as error:
        if error.status in (403, 404, 409, 422):
            return None
        raise


def _in_wrong_place(path: str) -> bool:
    folder, _, name = path.rpartition("/")
    if name not in ("fixcrew.yml", "fixcrew.yaml") or f"{folder}/" == FOLDER:
        return False
    return not folder or folder.split("/")[0] in (".github", "github", "workflows")


def _find_workflow(gh: Gh, facts: Facts) -> bool:
    """Look in other files if the usual one does not exist. True if one was found there."""
    for path in filter(_in_wrong_place, facts.files):
        facts.misplaced[path] = read_file(gh, path)
    if facts.workflow is not None:
        return False
    for path in facts.files:
        name = path.removeprefix(FOLDER)
        if path.startswith(FOLDER) and "/" not in name and name.endswith((".yml", ".yaml")):
            text = read_file(gh, path)
            if re.search(rf"uses:\s*{ACTION}@", text):
                facts.workflow_path, facts.workflow = path, text
                return True
    return False


def _actions_allowed(gh: Gh) -> bool | None:
    rules = _optional(lambda: gh.call("GET", "/actions/permissions"))
    if rules is None:
        return None
    if not rules["enabled"] or rules.get("allowed_actions") == "local_only":
        return False
    if rules.get("allowed_actions") != "selected":
        return True
    chosen = _optional(lambda: gh.call("GET", "/actions/permissions/selected-actions"))
    if chosen is None:
        return None
    patterns = chosen.get("patterns_allowed") or []
    return bool(chosen.get("github_owned_allowed")) and any(
        fnmatchcase(f"{ACTION}@main", pattern) for pattern in patterns
    )


def inspect(gh: Gh) -> Facts:
    """Ask everything at the same time. One question can take seconds on a slow network."""

    def ask(path: str) -> Callable[[], Any]:
        return lambda: _optional(lambda: gh.call("GET", path))

    def text(path: str) -> Callable[[], str | None]:
        return lambda: _optional(lambda: read_file(gh, path))

    questions: dict[str, Callable[[], Any]] = {
        "repo": lambda: gh.call("GET", ""),
        "tree": ask("/git/trees/HEAD?recursive=1"),
        "workflow": text(WORKFLOW_PATH),
        "settings": text(CONFIG_FILE),
        "permissions": ask("/actions/permissions/workflow"),
        "secrets": ask("/actions/secrets?per_page=100"),
        "shared": ask("/actions/organization-secrets?per_page=100"),
        "allowed": lambda: _actions_allowed(gh),
        "pulls": ask("/pulls?state=open&per_page=100"),
        "runs": lambda: _read_runs(gh, WORKFLOW_PATH),
        **{name: ask(f"/labels/{name}") for name in LABELS},
    }
    with ThreadPoolExecutor(len(questions)) as pool:
        jobs = {name: pool.submit(question) for name, question in questions.items()}
    # The first problem of the repo itself, such as "not found", explains all others.
    repo = jobs["repo"].result()
    found = {name: job.result() for name, job in jobs.items()}

    gh.repo = repo["full_name"]  # A renamed repo answers under its new name.
    permissions = found["permissions"] or {}
    secrets = None
    if found["secrets"] is not None:
        groups = (found["secrets"], found["shared"] or {})
        secrets = {item["name"] for group in groups for item in group.get("secrets", [])}
    files = (found["tree"] or {}).get("tree", [])
    facts = Facts(
        name=repo["full_name"],
        branch=repo["default_branch"],
        private=repo["private"],
        archived=repo["archived"],
        has_issues=repo["has_issues"],
        can_push=bool((repo.get("permissions") or {}).get("push")),
        files=[item["path"] for item in files if item["type"] == "blob"],
        workflow=found["workflow"],
        settings_text=found["settings"],
        actions_allowed=found["allowed"],
        pull_requests_allowed=permissions.get("can_approve_pull_request_reviews"),
        token_default=permissions.get("default_workflow_permissions"),
        labels={name for name in LABELS if found[name] is not None},
        secrets=secrets,
    )
    facts.workflow_state, facts.last_run = found["runs"]
    if _find_workflow(gh, facts):
        facts.workflow_state, facts.last_run = _read_runs(gh, facts.workflow_path)
    if workflow_kind(facts.workflow) in ("missing", "outdated"):
        facts.setup_pull = _find_setup_pull(gh, facts, found["pulls"] or [])
    return facts


def setup_pulls(gh: Gh, pulls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Those of `fixcrew init`. A fork can use the same branch name, so the repo must match."""
    return [
        pull
        for pull in pulls
        if pull["head"]["ref"].startswith(SETUP_BRANCH)
        and (pull["head"]["repo"] or {}).get("full_name") == gh.repo
    ]


def _find_setup_pull(gh: Gh, facts: Facts, pulls: list[dict[str, Any]]) -> str:
    for pull in setup_pulls(gh, pulls):
        ref = pull["head"]["ref"]
        text = _optional(lambda ref=ref: read_file(gh, facts.workflow_path, ref))
        if workflow_kind(text) == "current":
            return pull["html_url"]
    return ""


def _read_runs(gh: Gh, path: str) -> tuple[str | None, dict[str, Any] | None]:
    """The state of the workflow and its last run that has ended with a result."""
    address = f"/actions/workflows/{quote(path.removeprefix(FOLDER))}"
    with ThreadPoolExecutor(2) as pool:
        workflow = pool.submit(_optional, lambda: gh.call("GET", address))
        runs = pool.submit(_optional, lambda: gh.call("GET", f"{address}/runs?per_page=20"))
    state = (workflow.result() or {}).get("state")
    for run in (runs.result() or {}).get("workflow_runs", []):
        if run["conclusion"] in FAILED | {"success"}:  # Not skipped, cancelled or still running.
            return state, run
    return state, None


@dataclass(frozen=True)
class Check:
    status: Literal["ok", "waiting", "warning", "problem", "unknown"]
    text: str
    solution: str = ""


def examine(facts: Facts, folder: Path, t: Texts) -> list[Check]:
    """Turn the facts into sentences. Every problem says what to do next."""
    checks: list[Check] = []

    def add(status: Any, text: str, solution: str = "") -> None:
        checks.append(Check(status, text, solution))

    run_init = t("`fixcrew init` bunu düzeltir.", "`fixcrew init` fixes this.")
    if facts.archived:
        add(
            "problem",
            t("Repo arşivlenmiş, değiştirilemez.", "The repo is archived and cannot change."),
            t("Settings sayfasından arşivden çıkar", "Unarchive it on the Settings page")
            + f": {facts.url}/settings",
        )
    if not facts.has_issues:
        add(
            "problem",
            t("Issue'lar kapalı, FixCrew onları okur.", "Issues are off, FixCrew needs them."),
            t("Settings > General > Features altında Issues'u aç", "Turn on Issues in Settings")
            + f": {facts.url}/settings",
        )
    _examine_workflow(facts, t, add, run_init)
    _examine_access(facts, t, add, run_init)
    _examine_settings(facts, folder, t, add, run_init)
    if facts.last_run and facts.last_run["conclusion"] in FAILED:
        add(
            "warning",
            t("Son FixCrew çalışması hata vermiş.", "The last FixCrew run failed."),
            t("Nedenini burada gör", "See the reason here") + f": {facts.last_run['html_url']}",
        )
    return checks


def _examine_workflow(facts: Facts, t: Texts, add: Callable[..., None], run_init: str) -> None:
    path = facts.workflow_path
    kind = workflow_kind(facts.workflow)
    if facts.setup_pull:
        add(
            "waiting",
            t("Kurulum PR'ı hazır, birleştirmeni bekliyor.", "The setup is waiting to be merged."),
            t("Bak ve birleştir", "Look at it and merge it") + f": {facts.setup_pull}",
        )
        return
    if kind == "missing" and not facts.misplaced:
        add("problem", t("Workflow dosyası yok.", "The workflow file is missing."), run_init)
    elif kind == "current" and not indexes(facts.workflow or "", facts.branch):
        add(
            "warning",
            t(
                f"Arama indeksi hazırlanmaz: workflow dosyasında `{facts.branch}` branch'i yok.",
                f"The search index is not built: the workflow file does not name `{facts.branch}`.",
            ),
            run_init,
        )
    elif kind == "current":
        add("ok", t(f"Workflow dosyası güncel: {path}", f"The workflow file is up to date: {path}"))
    elif kind == "outdated":
        add(
            "problem",
            t("Workflow dosyası eski, yeni komutlar çalışmaz.", "The workflow file is outdated."),
            run_init,
        )
    elif kind == "changed":
        add(
            "warning",
            t(
                f"{path} hazır dosyadan farklı. Bilerek değiştirdiysen sorun yok.",
                f"{path} differs from our file. That is fine if you changed it on purpose.",
            ),
            t("Farkı görmek için `fixcrew init` çalıştır.", "`fixcrew init` shows the difference."),
        )
    for wrong in facts.misplaced:
        add(
            "problem" if kind == "missing" else "warning",
            t(
                f"Workflow dosyası yanlış yerde, GitHub onu görmüyor: {wrong}",
                f"The workflow file is in the wrong place, GitHub ignores it: {wrong}",
            ),
            run_init,
        )
    if (facts.workflow_state or "active") != "active":
        add(
            "problem",
            t("Workflow kapatılmış.", "The workflow is turned off."),
            t("Actions sayfasında FixCrew'u seçip aç", "Select FixCrew on the Actions page")
            + f": {facts.url}/actions",
        )


def _examine_access(facts: Facts, t: Texts, add: Callable[..., None], run_init: str) -> None:
    ask_owner = t(
        "Bunu yalnızca repo yöneticisi görebilir, ona sor.", "Only an admin can see this. Ask one."
    )
    actions = f"{facts.url}/settings/actions"
    if facts.actions_allowed is None:
        add(
            "unknown",
            t("Actions ayarları okunamadı.", "The Actions settings cannot be read."),
            ask_owner,
        )
    elif not facts.actions_allowed:
        add(
            "problem",
            t("GitHub Actions, FixCrew'a izin vermiyor.", "GitHub Actions does not allow FixCrew."),
            t(
                f"Actions'ı aç; yalnızca seçilenlere izin veriyorsan GitHub'ınkileri ve {ACTION}@* "
                f"adresini ekle: {actions}",
                f"Turn Actions on. If only selected ones are allowed, add those of GitHub and "
                f"{ACTION}@*: {actions}",
            ),
        )
    if facts.pull_requests_allowed is None:
        add("unknown", t("PR açma izni okunamadı.", "The PR permission cannot be read."), ask_owner)
    elif facts.pull_requests_allowed:
        add("ok", t("FixCrew PR açabilir.", "FixCrew can open pull requests."))
    else:
        add("problem", t("PR açma izni kapalı.", "FixCrew may not open pull requests."), run_init)
    if "ai-fix" in facts.labels:
        add("ok", t("`ai-fix` etiketi var.", "The label `ai-fix` exists."))
    else:
        add("problem", t("`ai-fix` etiketi yok.", "The label `ai-fix` is missing."), run_init)
    nvidia, gemini = KEYS
    if facts.secrets is None:
        add("unknown", t("Secret'lar okunamadı.", "The secrets cannot be read."), ask_owner)
        return
    if nvidia in facts.secrets:
        add("ok", t(f"{nvidia} kayıtlı.", f"{nvidia} is saved."))
    else:
        add("problem", t(f"{nvidia} eksik.", f"{nvidia} is missing."), run_init)
    if gemini in facts.secrets:
        add("ok", t(f"{gemini} kayıtlı.", f"{gemini} is saved."))
    else:
        add(
            "warning",
            t(
                f"{gemini} yok. Zorunlu değil, ama yedek modeller için önerilir.",
                f"{gemini} is missing. It is optional, but recommended for backup models.",
            ),
            run_init,
        )


def _examine_settings(
    facts: Facts, folder: Path, t: Texts, add: Callable[..., None], run_init: str
) -> None:
    try:
        settings = facts.settings()
    except ConfigError as error:
        add(
            "problem",
            t(f"{CONFIG_FILE} hatalı: {error}", f"{CONFIG_FILE} is wrong: {error}"),
            f"{facts.url}/edit/{facts.branch}/{CONFIG_FILE}",
        )
        return
    if facts.settings_text is not None:
        add("ok", t(f"{CONFIG_FILE} geçerli.", f"{CONFIG_FILE} is valid."))
    if facts.private and not settings.allow_private:
        add(
            "problem",
            t("Repo private ve FixCrew'a izin verilmemiş.", "The repo is private and not allowed."),
            run_init,
        )
    if settings.require_plan_approval and "ai-fix-approved" not in facts.labels:
        add(
            "problem",
            t("`ai-fix-approved` etiketi yok.", "The label `ai-fix-approved` is missing."),
            run_init,
        )
    runner = supported_runner(facts, folder, settings)
    if runner:
        add("ok", t(f"Testler {runner} ile çalışır.", f"Tests run with {runner}."))
    else:
        add(
            "warning",
            t(
                "Desteklenen bir test aracı bulunamadı: `/ask` ve `/review` çalışır, `ai-fix` "
                "çalışmaz.",
                "No supported test tool was found: `/ask` and `/review` work, `ai-fix` does not.",
            ),
            t("pytest, Jest ve Vitest destekleniyor.", "pytest, Jest and Vitest are supported."),
        )


def supported_runner(facts: Facts, folder: Path, settings: Settings) -> str:
    """The name of the test tool, or an empty string."""
    try:
        name = choose_runner(folder, settings).name
    except ServiceError:
        return ""
    if name == "pytest" and not any(path.endswith(".py") for path in facts.files):
        return ""  # pytest is also the answer for a repo without any known language.
    return name


SIGNS = {"ok": "✅", "waiting": "⏳", "warning": "⚠️ ", "problem": "❌", "unknown": "❔"}


def report(checks: list[Check], t: Texts) -> str:
    lines = []
    for check in checks:
        lines.append(f"{SIGNS[check.status]} {check.text}")
        if check.solution:
            lines.append(f"   → {check.solution}")
    problems = sum(check.status == "problem" for check in checks)
    lines.append("")
    if problems:
        lines.append(t(f"{problems} sorun var.", f"Problems found: {problems}."))
    elif any(check.status == "waiting" for check in checks):
        lines.append(
            t("PR birleşince FixCrew hazır olacak.", "FixCrew is ready after you merge it.")
        )
    else:
        lines.append(t("FixCrew kullanıma hazır.", "FixCrew is ready to use."))
    return "\n".join(lines)
