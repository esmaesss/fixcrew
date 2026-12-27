"""Summarize the GitHub Actions of a repo: what starts a job, and what may run at the same time.

This is read from the files by code. A model easily forgets that such rules exist at all.
"""

import re
from pathlib import PurePosixPath
from typing import Any

import yaml

from fixcrew.reader import RepoReader

FOLDER = PurePosixPath(".github/workflows")
MAX_FILES = 10
MAX_CHARS = 3000


def workflow_summary(reader: RepoReader) -> str:
    """Return one line per workflow and job, or nothing if there are none."""
    files = [path for path in reader.files if path.endswith((".yml", ".yaml"))]
    active = [path for path in files if PurePosixPath(path).parent == FOLDER]
    # An action or a template repo keeps the workflow for other repos somewhere else.
    others = [path for path in files if path not in active and _is_workflow(reader.text(path))]
    lines = []
    seen = set()
    for path in [*active, *others][:MAX_FILES]:
        text = reader.text(path)
        if text in seen:
            lines.append(f"  {path}: the same text as one above")
            continue
        seen.add(text)
        note = "" if path in active else " (not active in this repo, only an example or template)"
        try:
            lines += _workflow(path, text, note)
        except (yaml.YAMLError, RecursionError, ValueError):
            lines.append(f"  {path}: cannot be read as YAML")
    if (more := len(active) + len(others) - MAX_FILES) > 0:
        lines.append(f"  and {more} more")
    summary = "\n".join(lines)
    if len(summary) > MAX_CHARS:
        summary = summary[:MAX_CHARS].rsplit("\n", 1)[0] + "\n  (shortened)"
    return summary


def _is_workflow(text: str) -> bool:
    return bool(re.search(r"^jobs:", text, re.M) and re.search(r"^[\"']?on[\"']?:", text, re.M))


def _workflow(path: str, text: str, note: str) -> list[str]:
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        return [f"  {path}: empty"]
    # YAML 1.1 reads the key "on" as true.
    lines = [f"  {path}{note}, starts on: {_events(data.get('on', data.get(True)))}"]
    if "concurrency" in data:
        lines.append(f"    whole workflow: {_concurrency(data['concurrency'])}")
    jobs = data.get("jobs")
    for name, job in jobs.items() if isinstance(jobs, dict) else ():
        if not isinstance(job, dict):
            continue
        parts = []
        if "if" in job:
            parts.append(f"only if {_short(job['if'], 260)}")
        if "needs" in job:
            parts.append(f"after {_short(job['needs'])}")
        if "concurrency" in job:
            parts.append(_concurrency(job["concurrency"]))
        found = re.search(rf"^[ \t]+[\"']?{re.escape(str(name))}[\"']?[ \t]*:", text, re.M)
        line = f":{text.count(chr(10), 0, found.start()) + 1}" if found else ""
        lines.append(f"    job {name} ({path}{line}): {'; '.join(parts) or 'always'}")
    return lines


def _events(events: Any) -> str:
    if not isinstance(events, dict):
        return _short(events)
    described = []
    for event, rules in events.items():
        details = [f"{key} {_short(value)}" for key, value in _items(rules)]
        described.append(f"{event} ({', '.join(details)})" if details else str(event))
    return ", ".join(described)


def _concurrency(rule: Any) -> str:
    group, cancel, queue = rule, False, None
    if isinstance(rule, dict):
        group, cancel = rule.get("group"), rule.get("cancel-in-progress", False)
        queue = rule.get("queue")
    if cancel is True:
        effect = "a newer run cancels the one that is running"
    elif cancel is False:
        effect = "a newer run waits until the running one is done"
        effect += (
            ", up to 100 runs wait in line"
            if queue == "max"
            else ", only the newest waiting run is kept"
        )
    else:
        effect = f"a newer run cancels the running one if {_short(cancel)}"
    return f"concurrency: one run at a time per group {_short(group)}, {effect}"


def _items(rules: Any) -> list[tuple[Any, Any]]:
    if isinstance(rules, dict):
        return list(rules.items())
    if isinstance(rules, list):  # Such as the times of a schedule.
        return [pair for rule in rules[:5] if isinstance(rule, dict) for pair in rule.items()]
    return []


def _short(value: Any, limit: int = 120) -> str:
    """Only plain values. Nested ones could be made huge with a few YAML aliases."""
    if isinstance(value, list):
        value = ", ".join(str(item) for item in value[:10] if not isinstance(item, list | dict))
        value = f"[{value}]"
    elif isinstance(value, dict):
        return "(see the file)"
    text = " ".join(str(value).split())
    return text if len(text) <= limit else f"{text[:limit]}…"
