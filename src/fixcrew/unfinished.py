"""Tell people when a run was stopped, so that no comment says "working" forever.

A comment of a running job carries a hidden mark, and every final text replaces it. The last step
of the action looks for comments of its own run that still have the mark. It also runs after a
cancelled job. If a whole machine disappears, the next run in the same issue cleans up.
"""

import os
import re
from datetime import datetime, timedelta
from typing import Any, Protocol

from fixcrew.language import Texts

MARK = re.compile(r"<!-- fixcrew:working run=(\d*) lang=(tr|en) again=(\S+) -->")
KIND = re.compile(r"<!-- fixcrew:(?:fix|ask|review|question|undo) user=[^>]*-->")
# Longer than any job of our workflow may take. A fix updates its comment after every step.
SURELY_OVER = timedelta(minutes=70)


class Comments(Protocol):
    repo: str

    def pages(self, path: str, limit: int = 1000, **parameters: Any) -> list[dict[str, Any]]: ...
    def edit_comment(self, comment: int, body: str) -> None: ...


def working_mark(t: Texts, again: str) -> str:
    """`again` is what starts the work once more: a command or a label."""
    run = os.environ.get("GITHUB_RUN_ID", "")
    return f"<!-- fixcrew:working run={run} lang={t('tr', 'en')} again={again} -->"


def _explain(repo: str, body: str, mark: re.Match[str]) -> str:
    run, language, again = mark.groups()
    t = Texts(language == "tr")
    if again == "/ask":
        how = t("sorunu `/ask` ile yeniden yaz", "ask your question with `/ask` once more")
    elif again in ("/fix", "/fix-tests"):
        how = t(
            f"isteğini `{again}` ile yeniden yaz", f"write your request with `{again}` once more"
        )
    elif again.startswith("/"):
        how = t(f"yeniden `{again}` yaz", f"write `{again}` once more")
    else:
        how = t(f"`{again}` etiketini yeniden ekle", f"add the label `{again}` once more")
    text = t(
        "**Yarıda kaldı.** Çalışma iptal edildi, süresi doldu ya da beklenmedik şekilde durdu. "
        f"Yeniden denemek için {how}.",
        "**This was not finished.** The run was cancelled, took too long or stopped unexpectedly. "
        f"To try again, {how}.",
    )
    if run:
        server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
        log = t("Çalışmanın kaydı", "Log of the run")
        text += f" [{log}]({server}/{repo}/actions/runs/{run})"
    kind = KIND.search(body)  # Stays, because the run still counts for the limits of the day.
    return f"{kind[0]}\n{text}" if kind else text


def close_unfinished(
    github: Comments, issue: int, bot: str, *, run: str = "", now: datetime | None = None
) -> int:
    """Close the comments of this run, or with `now` those that are surely over."""
    closed = 0
    for comment in github.pages(f"/issues/{issue}/comments"):
        body = comment["body"] or ""
        mark = MARK.search(body)
        if not mark or comment["user"]["login"] != bot:
            continue
        changed = datetime.fromisoformat(comment.get("updated_at") or comment["created_at"])
        if (run and mark[1] == run) or (now and now - changed > SURELY_OVER):
            github.edit_comment(comment["id"], _explain(github.repo, body, mark))
            closed += 1
    return closed
