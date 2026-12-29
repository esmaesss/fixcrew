import threading
import time

import pytest

from fixcrew.crew import Step
from fixcrew.language import Texts
from fixcrew.live import LiveComment, live_comment

ENGLISH = Texts(False)


def test_shows_the_stage_and_the_time():
    steps = [Step("detective", "done", 5, 61.4)]
    text = live_comment(Texts(True), "dev", steps, "critic", "compare", 151)
    assert "| 🔄 | Eleştirmen | eski davranışı karşılaştırıyor |" in text
    assert "| ✅ | Dedektif | done (61 s) |" in text and "Geçen süre: 2 dk 31 sn" in text


def test_many_uses_of_a_tool_are_one_change():
    shown = []
    with LiveComment(ENGLISH, "dev", shown.append) as live:
        live.on_start("detective")
        for _ in range(5):
            live.on_stage("read")
    assert len(shown) == 2 and "reading the code" in shown[-1]


def test_refreshes_by_itself_and_never_after_the_final_text():
    shown, refreshed = [], threading.Event()

    def edit(text):
        shown.append(text)
        if len(shown) == 3:
            refreshed.set()

    with LiveComment(ENGLISH, "dev", edit, every=0.01) as live:
        assert refreshed.wait(5)
        live.finish("final")
        live.on_stage("read")
        live.on_start("coder")
        time.sleep(0.05)
    assert shown[-1] == "final"


def test_a_slow_refresh_cannot_write_over_the_final_text():
    shown, busy = [], threading.Event()

    def edit(text):
        if text != "final" and not busy.is_set():
            busy.set()
            time.sleep(0.1)  # GitHub is slow just when the work ends.
        shown.append(text)

    with LiveComment(ENGLISH, "dev", edit, every=0.01) as live:
        assert busy.wait(5)
        live.finish("final")
    assert shown[-1] == "final"


def test_a_failing_display_does_not_stop_the_work_but_the_final_text_must_arrive():
    def edit(text):
        raise ValueError

    with LiveComment(ENGLISH, "dev", edit, ignore=(ValueError,)) as live:
        live.on_start("detective")
        with pytest.raises(ValueError):
            live.finish("final")


def test_tools_of_another_agent_do_not_change_the_active_line():
    shown = []
    with LiveComment(ENGLISH, "dev", shown.append) as live:
        live.on_start("detective")
        live.on_use("detective", "read_file", "a.py")
        live.on_stage("check_test")
        live.on_use("planner", "read_file", "a.py")
        live.on_use("detective", "read_file", "a.py")
    assert live.stage == "check_test" and len(shown) == 3
