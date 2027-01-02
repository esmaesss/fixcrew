"""The comment that shows what the crew is doing right now."""

import threading
import time
from collections.abc import Callable
from typing import Self

from fixcrew.crew import Step
from fixcrew.language import Texts

AGENTS = ("detective", "planner", "coder", "tester", "critic")
REFRESH_SECONDS = 30


def live_comment(
    t: Texts, user: str, steps: list[Step], active: str, stage: str = "", seconds: float = 0
) -> str:
    """One line per agent: done, working or waiting."""
    names = {
        "detective": t("Dedektif", "Detective"),
        "planner": t("Planlayıcı", "Planner"),
        "coder": t("Kodcu", "Coder"),
        "tester": t("Testçi", "Tester"),
        "critic": t("Eleştirmen", "Critic"),
    }
    stages = {
        "read": t("kodu okuyor", "reading the code"),
        "try_test": t("yazdığı testi deniyor", "trying the test it wrote"),
        "read_amounts": t("tutarların birimine bakıyor", "looking at the units of amounts"),
        "check_test": t("yazdığı testi kontrol ediyor", "checking the test it wrote"),
        "in_the_way": t("bozulan eski testi inceliyor", "looking at the old test that broke"),
        "change_tests": t("engel olan testi düzenliyor", "adapting the test in the way"),
        "compare": t("eski davranışı karşılaştırıyor", "comparing the old behaviour"),
    }
    last = {step.agent: step for step in steps}
    attempt = sum(step.agent == "coder" for step in steps) + (active == "coder")
    lines = [
        f"<!-- fixcrew:fix user={user} -->",
        t("### FixCrew çalışıyor", "### FixCrew is working"),
    ]
    if attempt:
        lines.append(t(f"Deneme: {attempt}", f"Attempt: {attempt}"))
    lines += ["", f"| | {t('Ajan', 'Agent')} | {t('Durum', 'Status')} |", "|---|---|---|"]
    for agent in AGENTS:
        step = last.get(agent)
        icon = "🔄" if agent == active else "✅" if step else "⏳"
        status = (
            stages.get(stage, t("çalışıyor", "working"))
            if agent == active
            else f"{step.result} ({step.seconds:.0f} s)"
            if step
            else t("bekliyor", "waiting")
        )
        lines.append(f"| {icon} | {names[agent]} | {status} |")
    minutes, rest = divmod(int(seconds), 60)
    passed = t(f"{minutes} dk {rest} sn", f"{minutes} min {rest} s") if minutes else f"{rest} s"
    lines += ["", f"<sub>{t('Geçen süre', 'Time so far')}: {passed}</sub>"]
    return "\n".join(lines)


class LiveComment:
    """Keeps the comment fresh from a thread of its own, until the final text is written.

    `edit` writes the text and may fail: the display must never stop the work. The final text
    goes through the same lock, so that no late refresh can write over it.
    """

    def __init__(
        self,
        t: Texts,
        user: str,
        edit: Callable[[str], None],
        *,
        ignore: tuple[type[Exception], ...] = (),
        every: float = REFRESH_SECONDS,
    ) -> None:
        self.t, self.user, self.edit, self.ignore, self.every = t, user, edit, ignore, every
        self.steps: list[Step] = []
        self.active = self.stage = ""
        self._started = time.monotonic()
        self._lock = threading.Lock()
        self._over = threading.Event()
        self._thread = threading.Thread(target=self._refresh, daemon=True)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        with self._lock:
            self._over.set()

    @property
    def over(self) -> bool:
        return self._over.is_set()

    def text(self) -> str:
        passed = time.monotonic() - self._started
        return live_comment(self.t, self.user, self.steps, self.active, self.stage, passed)

    def _refresh(self) -> None:
        while not self._over.wait(self.every):
            self._show()

    def _show(self) -> None:
        with self._lock:
            if self._over.is_set():
                return
            try:
                self.edit(self.text())
            except self.ignore:
                pass

    def on_start(self, agent: str) -> None:
        self.active, self.stage = agent, ""
        self._show()

    def on_stage(self, stage: str) -> None:
        if stage != self.stage:  # An agent uses many tools, but that is one line for people.
            self.stage = stage
            self._show()

    def on_use(self, agent: str, tool: str, detail: str) -> None:
        # The Planner may already work while the Detective's line is still the active one.
        if agent == self.active and not self.stage:
            self.on_stage("read")

    def on_step(self, step: Step) -> None:
        self.steps.append(step)
        self.active = self.stage = ""
        self._show()

    def finish(self, body: str) -> None:
        with self._lock:
            self._over.set()
            self.edit(body)


class UndoComment(LiveComment):
    """Shows what `/undo` is doing: lines that stay, and the present step."""

    notes = ""

    def text(self) -> str:
        t, seconds = self.t, int(time.monotonic() - self._started)
        mark = f"<!-- fixcrew:undo user={self.user} -->"
        title = t("### FixCrew geri almaya çalışıyor", "### FixCrew is working on the undo")
        step = f"\n🔄 {self.stage}\n" if self.stage else ""
        passed = f"<sub>{t('Geçen süre', 'Time so far')}: {seconds} s</sub>"
        return f"{mark}\n{title}\n{self.notes}{step}\n{passed}"

    def say(self, stage: str, note: str = "") -> None:
        if note:
            self.notes += f"\n{note}\n"
        self.on_stage(stage)
