"""`fixcrew init`: set up a GitHub repo.

Every change is shown first and needs a yes. Files are added with a pull request that the user
merges. It can be run again at any time: what is already done is left alone.
"""

import difflib
import re
from collections.abc import Callable
from pathlib import Path
from typing import Literal, Protocol

import httpx

from fixcrew.config import CONFIG_FILE, ConfigError, parse_settings
from fixcrew.doctor import (
    KEYS,
    LABELS,
    SETUP_BRANCH,
    Facts,
    examine,
    fingerprint,
    indexes,
    inspect,
    read_file,
    setup_pulls,
    supported_runner,
    workflow_for,
    workflow_kind,
)
from fixcrew.gh import Gh, GhError, NotReady
from fixcrew.language import Texts
from fixcrew.llm import BASE_URLS, KEY_NAMES, NEMOTRON

KEY_PAGES = {
    "NVIDIA_API_KEY": "https://build.nvidia.com",
    "GEMINI_API_KEY": "https://aistudio.google.com/apikey",
}
PROVIDERS = {name: provider for provider, name in KEY_NAMES.items()}

KeyState = Literal["works", "refused", "unknown"]


class Console(Protocol):
    def say(self, text: str = "") -> None: ...
    def agree(self, question: str) -> bool:
        """Only a clear yes counts. Enter means no."""
        ...

    def secret(self, question: str) -> str:
        """Read a line without showing it."""
        ...


class Stopped(Exception):
    """The user said no, or it cannot go on. The message says why."""


def clean_key(name: str, text: str) -> str:
    """Accept a whole `NAME=value` line and quotes too, because people copy those."""
    return text.strip().removeprefix("export ").removeprefix(f"{name}=").strip().strip("\"'")


def check_key(name: str, key: str, *, transport: httpx.BaseTransport | None = None) -> KeyState:
    """Try the key with the smallest possible request."""
    if not re.fullmatch(r"[\x21-\x7e]+", key):
        return "refused"  # A space or a line break inside: something else was copied.
    provider = PROVIDERS[name]
    headers = {"Authorization": f"Bearer {key}"}
    with httpx.Client(base_url=BASE_URLS[provider], timeout=45, transport=transport) as http:
        try:
            if provider == "nvidia":
                data = {
                    "model": NEMOTRON.removeprefix("nvidia/"),
                    "messages": [{"role": "user", "content": "hi"}],
                    "max_tokens": 1,
                }
                status = http.post("/chat/completions", json=data, headers=headers).status_code
            else:
                status = http.get("/models", headers=headers).status_code
        except httpx.HTTPError:
            return "unknown"
    if status in (200, 429):  # 429: the key is right, but today's free requests are used up.
        return "works"
    # Google answers 400 to a wrong key. For NVIDIA 400 would be about the request.
    refused = (401, 403) if provider == "nvidia" else (400, 401, 403)
    return "refused" if status in refused else "unknown"


def allow_private(text: str | None) -> str:
    """Add the setting and keep everything else of the file, comments included."""
    line = "allow_private: true"
    if not text or not text.strip():
        return f"{line}\n"
    changed, count = re.subn(r"(?m)^allow_private\s*:[^#\n]*?(?=\s*(?:#.*)?$)", line, text)
    result = changed if count else f"{text.rstrip()}\n{line}\n"
    if not parse_settings(result).allow_private:
        raise ConfigError(f"`{line}` could not be added to {CONFIG_FILE}")
    return result


class Installer:
    def __init__(
        self,
        gh: Gh,
        folder: Path,
        t: Texts,
        console: Console,
        *,
        local_keys: dict[str, str] | None = None,
        try_key: Callable[[str, str], KeyState] = check_key,
    ) -> None:
        self.gh = gh
        self.folder = folder
        self.t = t
        self.console = console
        self.local_keys = local_keys or {}
        self.try_key = try_key
        self.left: list[str] = []  # What somebody has to do by hand.

    def run(self) -> str:
        """Return the address of the pull request, or an empty string if none is needed."""
        t, say = self.t, self.console.say
        say(t("Repo inceleniyor…", "Looking at the repo…"))
        facts = inspect(self.gh)
        self._refuse_if_impossible(facts)
        say(f"\nRepo: {facts.name} ({self._describe(facts)})")
        files = self._files(facts)
        self._note_what_only_people_can_do(facts)
        url = self._same_pull_request(files) if files else ""
        if url:
            files = {}
        plan = self._plan(facts, files)
        if not plan and (url or self.left):
            self._finish(facts, url)
            return url
        if not plan:
            say(t("\nHer şey zaten hazır.", "\nEverything is already set up."))
            return ""
        say(t("\nYapılacaklar:", "\nThis will be done:"))
        for number, line in enumerate(plan, 1):
            say(f"  {number}. {line}")
        if not self.console.agree(t("\nDevam edilsin mi?", "\nGo on?")):
            raise Stopped(t("Hiçbir şey değiştirilmedi.", "Nothing was changed."))
        say()
        self._allow_pull_requests(facts)
        self._add_labels(facts)
        self._add_keys(facts)
        if files:
            url = self._open_pull_request(facts, files)
        self._finish(facts, url)
        return url

    def _refuse_if_impossible(self, facts: Facts) -> None:
        t = self.t
        if facts.archived:
            raise Stopped(t("Repo arşivlenmiş, değiştirilemez.", "The repo is archived."))
        if not facts.files:
            raise Stopped(
                t(
                    "Repo boş. Önce kodunu gönder: git push",
                    "The repo is empty. Send your code first: git push",
                )
            )
        if not facts.can_push:
            raise Stopped(
                t(
                    f"{facts.name} reposuna yazma yetkin yok. Repo sahibinden `fixcrew init` "
                    "çalıştırmasını iste.",
                    f"You cannot write to {facts.name}. Ask the owner to run `fixcrew init`.",
                )
            )
        try:
            facts.settings()
        except ConfigError as error:
            raise Stopped(
                t(f"Önce {CONFIG_FILE} düzeltilmeli", f"{CONFIG_FILE} must be corrected first")
                + f": {error}"
            ) from error

    def _note_what_only_people_can_do(self, facts: Facts) -> None:
        for check in examine(facts, self.folder, self.t):
            if check.status == "problem" and "fixcrew init" not in check.solution:
                self.left.append(f"{check.text} {check.solution}")
        if facts.secrets is None:
            self.left.append(
                self.t(
                    f"Secret'ları görme yetkin yok. Yöneticiye {KEYS[0]} kayıtlı mı diye sor",
                    f"You may not see the secrets. Ask an admin if {KEYS[0]} is saved",
                )
                + f": {facts.url}/settings/secrets/actions"
            )

    def _describe(self, facts: Facts) -> str:
        t = self.t
        seen = t("private", "private") if facts.private else t("herkese açık", "public")
        runner = supported_runner(facts, self.folder, facts.settings())
        return f"{seen}, {runner or t('test aracı bulunamadı', 'no supported test tool')}"

    def _files(self, facts: Facts) -> dict[str, str | None]:
        """New contents per path. None removes a file."""
        t, say = self.t, self.console.say
        files: dict[str, str | None] = {}
        template = workflow_for(facts.branch)
        kind = workflow_kind(facts.workflow)
        other_branch = kind == "current" and not indexes(facts.workflow or "", facts.branch)
        if kind in ("missing", "outdated") or other_branch:
            files[facts.workflow_path] = template
        elif kind == "changed":
            say(
                t(
                    f"\n{facts.workflow_path} hazır dosyadan farklı (- seninki, + hazır olan):\n",
                    f"\n{facts.workflow_path} differs from our file (- yours, + ours):\n",
                )
            )
            lines = difflib.unified_diff(
                (facts.workflow or "").splitlines(), template.splitlines(), lineterm="", n=1
            )
            say("\n".join(list(lines)[2:]))
            question = t(
                "\nHazır dosyayla değiştirilsin mi? Kendi değişikliklerin silinir.",
                "\nReplace it with our file? Your own changes would be gone.",
            )
            if self.console.agree(question):
                files[facts.workflow_path] = template
        for path, text in facts.misplaced.items():
            if workflow_kind(text) == "changed":
                self.left.append(
                    t(
                        f"{path} yanlış yerde ve değiştirilmiş. İçine bakıp sil.",
                        f"{path} is in the wrong place and was changed. Look at it and delete it.",
                    )
                )
            else:
                files[path] = None
        if facts.private and not facts.settings().allow_private:
            say(
                t(
                    "\nBu repo private. FixCrew, ilgili kod parçalarını NVIDIA ve Google'a "
                    "gönderir. Ücretsiz planlarda içerik kaydedilip ürün geliştirmede "
                    "kullanılabilir.",
                    "\nThis repo is private. FixCrew sends relevant code to NVIDIA and Google. On "
                    "free plans it may be stored and used to improve their products.",
                )
            )
            if not self.console.agree(t("Kabul ediyor musun?", "Do you accept this?")):
                raise Stopped(t("Hiçbir şey değiştirilmedi.", "Nothing was changed."))
            files[CONFIG_FILE] = allow_private(facts.settings_text)
        return files

    def _missing_labels(self, facts: Facts) -> list[str]:
        wanted = ["ai-fix"]
        if facts.settings().require_plan_approval:
            wanted.append("ai-fix-approved")
        return [name for name in wanted if name not in facts.labels]

    def _missing_keys(self, facts: Facts) -> list[str]:
        if facts.secrets is None:  # We cannot see them, and must not overwrite one that exists.
            return []
        return [name for name in KEYS if name not in facts.secrets]

    def _plan(self, facts: Facts, files: dict[str, str | None]) -> list[str]:
        t = self.t
        plan = []
        if not facts.pull_requests_allowed:
            plan.append(
                t(
                    "GitHub Actions'a PR açma izni verilecek (FixCrew PR onaylamaz, birleştirmez)",
                    "Allow GitHub Actions to open pull requests (FixCrew never approves or merges)",
                )
            )
        for name in self._missing_labels(facts):
            plan.append(t(f"`{name}` etiketi oluşturulacak", f"Create the label `{name}`"))
        for name in self._missing_keys(facts):
            optional = "" if name == KEYS[0] else t(" (isteğe bağlı)", " (optional)")
            plan.append(
                t(
                    f"{name} sorulup GitHub'ın kasasına konacak{optional}",
                    f"Ask for {name} and save it as a GitHub secret{optional}",
                )
            )
        for path, text in files.items():
            if text is None:
                plan.append(t(f"PR ile silinecek: {path}", f"Remove with a pull request: {path}"))
            elif path in facts.files:
                plan.append(
                    t(f"PR ile güncellenecek: {path}", f"Update with a pull request: {path}")
                )
            else:
                plan.append(t(f"PR ile eklenecek: {path}", f"Add with a pull request: {path}"))
        return plan

    def _attempt(self, action: Callable[[], object], done: str, by_hand: str) -> bool:
        """Do one step. If it is not allowed, note it for the owner and go on."""
        try:
            action()
        except NotReady:
            raise
        except GhError as error:
            self.console.say(f"❌ {error}")
            self.left.append(by_hand)
            return False
        self.console.say(f"✅ {done}")
        return True

    def _allow_pull_requests(self, facts: Facts) -> None:
        if facts.pull_requests_allowed:
            return
        t = self.t
        data: dict[str, object] = {"can_approve_pull_request_reviews": True}
        if facts.token_default:
            data["default_workflow_permissions"] = facts.token_default  # Keep it as it is.
        self._attempt(
            lambda: self.gh.call("PUT", "/actions/permissions/workflow", data),
            t("PR açma izni verildi", "Pull requests are allowed"),
            t(
                "Repo yöneticisi 'Allow GitHub Actions to create and approve pull requests' "
                "kutusunu işaretlesin",
                "An admin ticks 'Allow GitHub Actions to create and approve pull requests'",
            )
            + f": {facts.url}/settings/actions",
        )

    def _add_labels(self, facts: Facts) -> None:
        t = self.t
        for name in self._missing_labels(facts):
            data = {"name": name, "color": LABELS[name], "description": "FixCrew"}
            self._attempt(
                lambda data=data: self.gh.call("POST", "/labels", data),
                t(f"`{name}` etiketi oluşturuldu", f"Created the label `{name}`"),
                t(f"`{name}` etiketini oluştur", f"Create the label `{name}`")
                + f": {facts.url}/labels",
            )

    def _add_keys(self, facts: Facts) -> None:
        t = self.t
        page = f"{facts.url}/settings/secrets/actions"
        for name in self._missing_keys(facts):
            by_hand = t(f"{name} secret'ını ekle: {page}", f"Add the secret {name}: {page}")
            key = self._get_key(name)
            if key:
                self._attempt(
                    lambda name=name, key=key: self.gh.set_secret(name, key),
                    t(f"{name} GitHub'ın kasasına kondu", f"{name} is saved as a GitHub secret"),
                    by_hand,
                )
            elif name == KEYS[0]:
                self.left.append(by_hand)

    def _get_key(self, name: str) -> str:
        t, say = self.t, self.console.say
        local = self.local_keys.get(name, "")
        if local and self.console.agree(
            t(
                f"Bu bilgisayarda bir {name} buldum. GitHub'a da o konsun mu?",
                f"I found a {name} on this computer. Save that one on GitHub too?",
            )
        ):
            if self._usable(name, local):
                return local
        say(t(f"\n{name} al: {KEY_PAGES[name]}", f"\nGet a {name}: {KEY_PAGES[name]}"))
        for _ in range(3):
            key = clean_key(
                name,
                self.console.secret(
                    t(
                        "Yapıştırıp Enter'a bas (ekranda görünmez, atlamak için boş bırak): ",
                        "Paste it and press Enter (it stays hidden, leave empty to skip): ",
                    )
                ),
            )
            if not key:
                return ""
            if self._usable(name, key):
                return key
        return ""

    def _usable(self, name: str, key: str) -> bool:
        t, say = self.t, self.console.say
        if name != KEYS[0] and key.startswith("nvapi-"):
            say(t("❌ Bu bir NVIDIA anahtarı.", "❌ This is an NVIDIA key."))
            return False
        state = self.try_key(name, key)
        if state == "refused":
            say(
                t(
                    "❌ Bu anahtar kabul edilmedi. Tamamını kopyaladığından emin ol.",
                    "❌ This key was refused. Make sure that you copied all of it.",
                )
            )
        if state == "unknown":
            return self.console.agree(
                t(
                    "Servis şu an cevap vermiyor, anahtar denenemedi. Yine de kaydedilsin mi?",
                    "The service does not answer, so the key was not tested. Save it anyway?",
                )
            )
        return state == "works"

    def _open_pull_request(self, facts: Facts, files: dict[str, str | None]) -> str:
        t, say = self.t, self.console.say
        by_hand = t("`fixcrew init` komutunu yeniden çalıştır", "Run `fixcrew init` again")
        try:
            scopes = self.gh.scopes()
            if scopes is not None and "workflow" not in scopes:
                raise GhError(
                    t(
                        "GitHub girişinin workflow dosyası ekleme izni yok. Şunu çalıştır: "
                        "gh auth refresh -h github.com -s workflow",
                        "Your GitHub login may not add workflow files. Run: "
                        "gh auth refresh -h github.com -s workflow",
                    )
                )
            url = self._create_pull_request(facts, files)
        except NotReady:
            raise
        except GhError as error:
            say(f"❌ {error}")
            self.left.append(by_hand)
            return ""
        say(t(f"✅ PR açıldı: {url}", f"✅ Opened a pull request: {url}"))
        return url

    def _same_pull_request(self, files: dict[str, str | None]) -> str:
        """An open one from an earlier run that makes exactly these changes."""
        for pull in setup_pulls(self.gh, self.gh.call("GET", "/pulls?state=open&per_page=100")):
            ref = pull["head"]["ref"]
            if all(self._has(path, text, ref) for path, text in files.items()):
                return pull["html_url"]
        return ""

    def _has(self, path: str, text: str | None, ref: str) -> bool:
        try:
            there = read_file(self.gh, path, ref)
        except GhError as error:
            if error.status != 404:
                raise
            return text is None
        return text is not None and fingerprint(there) == fingerprint(text)

    def _create_pull_request(self, facts: Facts, files: dict[str, str | None]) -> str:
        t, call = self.t, self.gh.call
        parent = call("GET", "/commits/HEAD")
        entries = []
        for path, text in files.items():
            entry: dict[str, object] = {"path": path, "mode": "100644", "type": "blob"}
            entries.append(entry | ({"sha": None} if text is None else {"content": text}))
        base = parent["commit"]["tree"]["sha"]
        tree = call("POST", "/git/trees", {"base_tree": base, "tree": entries})
        title = t("FixCrew'u ekle", "Add FixCrew")
        commit = call(
            "POST",
            "/git/commits",
            {"message": title, "tree": tree["sha"], "parents": [parent["sha"]]},
        )
        branch = f"{SETUP_BRANCH}-{commit['sha'][:7]}"
        call("POST", "/git/refs", {"ref": f"refs/heads/{branch}", "sha": commit["sha"]})
        changed = "\n".join(
            f"- `{path}`" + (t(" (silinir)", " (removed)") if text is None else "")
            for path, text in files.items()
        )
        body = t(
            "Bu PR birleşince FixCrew bu repoda çalışır:\n\n"
            "- Issue'ya `ai-fix` etiketi koy: hatayı testle kanıtlar, düzeltir ve PR açar\n"
            "- PR'a `/fix <isteğin>` yaz: PR'ı değiştirir ve test eder\n"
            "- PR'a `/undo` yaz: `/fix` ile eklediği değişiklikleri listeler ve geri alır\n"
            "- PR'a `/review` yaz: değişikliği inceler\n"
            "- Yoruma ya da yeni bir issue'ya `/ask <soru>` yaz: kod hakkındaki soruyu cevaplar\n\n"
            "Her push'tan sonra arama indeksi güncellenir; ilki büyük repolarda uzun sürebilir.\n\n"
            "FixCrew hiçbir PR'ı onaylamaz ve birleştirmez.\n\nDeğişen dosyalar:\n",
            "After this is merged, FixCrew works in this repo:\n\n"
            "- Add the label `ai-fix` to an issue: it proves the bug, fixes it and opens a pull "
            "request\n- Write `/fix <your request>` in a pull request: it changes and tests it\n"
            "- Write `/undo` in a pull request: it lists what it added for `/fix` and takes it "
            "back\n- Write `/review` in a pull request: it reviews the change\n"
            "- Write `/ask <question>` in a comment or a new issue: it answers questions "
            "about the code\n\n"
            "Every push updates the search index. The first time can take long in a big repo.\n\n"
            "FixCrew never approves or merges a pull request.\n\nChanged files:\n",
        )
        data = {"title": title, "head": branch, "base": facts.branch, "body": body + changed}
        try:
            return call("POST", "/pulls", data)["html_url"]
        except GhError:
            call("DELETE", f"/git/refs/heads/{branch}")  # Ours, and useless without the request.
            raise

    def _finish(self, facts: Facts, url: str) -> None:
        t, say = self.t, self.console.say
        if self.left:
            say(t("\nElle yapılması gerekenler:", "\nTo do by hand:"))
            for line in self.left:
                say(f"  - {line}")
        if url:
            say(
                t(
                    f"\nSıradaki adım: PR'a bakıp birleştir.\n  {url}",
                    f"\nNext step: look at the pull request and merge it.\n  {url}",
                )
            )
        elif not self.left:
            say(
                t(
                    f"\nHazır. Denemek için bir issue'ya `/ask bu proje ne yapıyor?` yaz.\n"
                    f"  {facts.url}/issues",
                    f"\nReady. To try it, write `/ask what does this project do?` in an issue.\n"
                    f"  {facts.url}/issues",
                )
            )
