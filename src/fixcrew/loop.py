"""Let a model use read-only tools until it hands in a checked answer."""

import json
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

from fixcrew.index import UI_KINDS, RepoIndex
from fixcrew.llm import ModelClient
from fixcrew.models import CodeRef
from fixcrew.parsing import Fact
from fixcrew.ports import ServiceError

MAX_RESULT_CHARS = 14_000
MAX_CONVERSATION_CHARS = 260_000


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, dict[str, Any]]
    run: Callable[..., str]
    optional: tuple[str, ...] = ()

    def spec(self) -> dict[str, Any]:
        required = [name for name in self.parameters if name not in self.optional]
        schema = {"type": "object", "properties": self.parameters, "required": required}
        return _function(self.name, self.description, schema)


def _function(name: str, description: str, schema: dict[str, Any]) -> dict[str, Any]:
    function = {"name": name, "description": description, "parameters": schema}
    return {"type": "function", "function": function}


def plain_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Pydantic's schema without `$ref`, which not every provider understands."""
    schema = model.model_json_schema()
    definitions = schema.pop("$defs", {})

    def expand(value: Any) -> Any:
        if isinstance(value, list):
            return [expand(item) for item in value]
        if not isinstance(value, dict):
            return value
        if "$ref" in value:
            return expand(definitions[value["$ref"].rsplit("/", 1)[-1]])
        return {
            key: expand(item)
            for key, item in value.items()
            if not (key == "title" and isinstance(item, str))
        }

    return expand(schema)


@dataclass
class Toolbox:
    """The read-only tools, and a record of what was really looked at."""

    index: RepoIndex
    client: ModelClient | None = None
    on_use: Callable[[str, str], None] = lambda name, detail: None
    seen: dict[str, set[int]] = field(default_factory=dict)
    searches: list[str] = field(default_factory=list)

    def mark_seen(self, path: str, start: int, end: int) -> None:
        self.seen.setdefault(path, set()).update(range(start, end + 1))

    def was_seen(self, ref: CodeRef) -> bool:
        """The file and lines exist and at least one of the lines was shown to the model."""
        lines = self.seen.get(ref.path, set())
        return self.index.reader.valid_ref(ref) and any(
            line in lines for line in range(ref.start_line, ref.end_line + 1)
        )

    def show(self, path: str, start: int, end: int) -> str:
        lines = self.index.reader.lines(path)
        end = min(end, len(lines))
        self.mark_seen(path, start, end)
        body = "\n".join(f"{n}: {lines[n - 1][:400]}" for n in range(start, end + 1))
        return f"### {path} lines {start}-{end} of {len(lines)}\n{body}"

    def project_map(self) -> str:
        return self.index.project_map()

    def list_files(self, pattern: str = "*") -> str:
        files = self.index.reader.glob(pattern)
        more = f"\n... and {len(files) - 300} more" if len(files) > 300 else ""
        return "\n".join(files[:300]) + more if files else "No file matches"

    def read_file(self, path: str, start_line: int = 1, end_line: int = 0) -> str:
        path = path.strip().removeprefix("./")
        try:
            total = len(self.index.reader.lines(path))
        except KeyError:
            close = self.index.reader.glob("*" + path.rsplit("/", 1)[-1] + "*")[:8]
            return f"{path} does not exist or is not readable. Similar: {', '.join(close)}"
        if total == 0:
            return f"{path} is empty"
        start = max(1, min(int(start_line), total))
        end = int(end_line) if int(end_line) >= start else start + 249
        return self.show(path, start, min(end, start + 399))

    def search_text(self, words: str, files: str = "*") -> str:
        terms = [word.strip() for word in words.split("|") if word.strip()]
        self.searches.append(" | ".join(terms) + (f" in {files}" if files != "*" else ""))
        found = self.index.reader.search(terms, files)
        for match in found:
            self.mark_seen(match.path, match.line, match.line)
        note = "\n(only the first 80 results are shown)" if len(found) == 80 else ""
        return "\n".join(f"{m.path}:{m.line}: {m.text}" for m in found) + note or "No results"

    def find_symbol(self, name: str) -> str:
        self.searches.append(f"definition of {name}")
        symbols = self.index.symbols(name)
        if not symbols:
            return f"No function or class named {name}"
        exact = [s for s in symbols if s.name.lower() == name.split(".")[-1].strip("()` ").lower()]
        if not exact or len(exact) > 3:
            return "\n".join(
                f"{s.kind} {s.qualified} at {s.path}:{s.start}-{s.end}: {s.signature[:200]}"
                for s in symbols
            )
        return "\n\n".join(self.show(s.path, s.start, min(s.end, s.start + 200)) for s in exact)

    def find_uses(self, name: str) -> str:
        short = name.split(".")[-1].strip("()` ")
        self.searches.append(f"uses of {short}")
        calls = self.index.facts("call", name=short, limit=60)
        for call in calls:
            self.mark_seen(call.path, call.line, call.line)
        rows = []
        for call in calls:
            inside = self.index.enclosing(call.path, call.line) or "module level"
            rows.append(f"{call.path}:{call.line}: {call.detail} (inside {inside})")
        seen = {(c.path, c.line) for c in calls}
        for match in self.index.reader.search([short], limit=60):
            if (match.path, match.line) not in seen:
                self.mark_seen(match.path, match.line, match.line)
                rows.append(f"{match.path}:{match.line}: {match.text} (mention)")
        return "\n".join(rows[:80]) or f"{short} is not used anywhere"

    def search_meaning(self, question: str) -> str:
        self.searches.append(question)
        chunks = self.index.search(question, self.client)
        return "\n\n".join(self.show(c.path, c.start, c.end) for c in chunks) or "No results"

    def list_ui(self, words: str = "") -> str:
        """Buttons and other visible elements, with the code that runs on a click."""
        self.searches.append(f"UI elements {words}".strip())
        terms = [word.strip().lower() for word in words.split("|") if word.strip()]

        def fits(fact: Fact) -> bool:
            text = f"{fact.kind} {fact.name} {fact.detail} {fact.path}".lower()
            return not terms or any(term in text for term in terms)

        found = [fact for fact in self.index.facts(*UI_KINDS, limit=2000) if fits(fact)]
        for fact in found[:150]:
            self.mark_seen(fact.path, fact.line, fact.line)
        rows = [f'{f.path}:{f.line}: <{f.kind}> "{f.name}" {f.detail}' for f in found[:150]]
        return "\n".join(rows) or "No matching UI elements"

    def tools(self) -> list[Tool]:
        text = {"type": "string"}
        number = {"type": "integer"}
        return [
            Tool("project_map", "Languages, folders, routes and classes", {}, self.project_map),
            Tool(
                "list_files",
                "List files that match a pattern such as src/*.py",
                {"pattern": text},
                self.list_files,
                ("pattern",),
            ),
            Tool(
                "read_file",
                "Read lines of a file. Give a line range for long files",
                {"path": text, "start_line": number, "end_line": number},
                self.read_file,
                ("start_line", "end_line"),
            ),
            Tool(
                "search_text",
                "Find lines that contain a word. Separate alternatives with |, "
                "for example: superadmin|super_user|is_root",
                {"words": text, "files": {**text, "description": "Optional pattern: *.py"}},
                self.search_text,
                ("files",),
            ),
            Tool(
                "find_symbol",
                "Show the full code of a function or class by name, for example Cart.total",
                {"name": text},
                self.find_symbol,
            ),
            Tool("find_uses", "Who calls or mentions this name", {"name": text}, self.find_uses),
            Tool(
                "search_meaning",
                "Search code and documents by meaning. Use English words",
                {"question": text},
                self.search_meaning,
            ),
            Tool(
                "list_ui",
                "List buttons, forms, inputs and links with their click handlers. "
                "Optionally filter with words separated by |",
                {"words": text},
                self.list_ui,
                ("words",),
            ),
        ]


class Rejected(Exception):
    """The answer has the right shape but is not acceptable. The message goes to the model."""


@dataclass(frozen=True)
class LoopResult[T]:
    value: T
    tokens: int
    models: list[str]


def _shorten(messages: list[dict[str, Any]]) -> None:
    """Drop the oldest tool results when the conversation becomes too long."""
    size = sum(len(json.dumps(message)) for message in messages)
    for message in messages:
        if size <= MAX_CONVERSATION_CHARS:
            return
        if message["role"] == "tool" and len(message["content"]) > 200:
            size -= len(message["content"])
            message["content"] = "(removed to save space, read it again if you need it)"


def run_loop[T: BaseModel](
    client: ModelClient,
    role: str,
    system: str,
    request: str,
    answer_type: type[T],
    tools: Iterable[Tool] = (),
    *,
    history: Iterable[dict[str, str]] = (),
    check: Callable[[T], None] = lambda answer: None,
    on_use: Callable[[str, str], None] = lambda name, detail: None,
    max_steps: int = 15,
    max_seconds: float = 300,
    max_tokens: int = 300_000,
    clock: Callable[[], float] = time.monotonic,
) -> LoopResult[T]:
    """Raise ServiceError if there is no usable answer in the end."""
    available = {tool.name: tool for tool in tools}
    submit = _function("submit", "Hand in your final answer", plain_schema(answer_type))
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        *history,
        {"role": "user", "content": request},
    ]
    started = clock()
    tokens = 0
    models: list[str] = []

    def remind(note: str) -> None:
        # Without the reminder, weaker models answer the note instead of the request.
        content = (
            f"[Automatic note from the program, not from the user] {note}\nDo not mention this "
            f"note. The request you have to answer is still:\n{request[:500]}"
        )
        messages.append({"role": "user", "content": content})

    problem = "no answer was handed in"
    extra_tries = 3  # After the budget is used up, for handing in and correcting the answer.
    step = 0
    while True:
        out_of_budget = step >= max_steps or clock() - started > max_seconds or tokens > max_tokens
        if out_of_budget:
            if extra_tries == 0:
                raise ServiceError(f"The model gave no usable answer: {problem}")
            extra_tries -= 1
        only_submit = out_of_budget or not available
        if out_of_budget and available:
            remind(
                "Your research budget is used up. Call submit now with what you know, and say "
                "what is missing."
            )
        _shorten(messages)
        specs = [submit] if only_submit else [*(t.spec() for t in available.values()), submit]
        choice = {"type": "function", "function": {"name": "submit"}} if only_submit else "auto"
        reply = client.chat(role, messages, tools=specs, tool_choice=choice)
        step += 1
        tokens += reply.tokens
        if reply.model not in models:
            models.append(reply.model)
        messages.append(reply.as_message())

        if not reply.tool_calls:
            # Some models write the JSON as text instead of calling the tool.
            answer, problem = _parse_answer(answer_type, _json_part(reply.text), check)
            if answer is not None:
                return LoopResult(answer, tokens, models)
            remind(f"Hand in your answer by calling submit. {problem}")
            if not available:
                step = max(step, max_steps)
            continue
        for call in reply.tool_calls:
            if call.name == "submit":
                answer, problem = _parse_answer(answer_type, call.arguments, check)
                if answer is not None:
                    return LoopResult(answer, tokens, models)
                result = f"Not accepted: {problem}"
                if not available:
                    step = max(step, max_steps)
            else:
                result = _use_tool(available, call.name, call.arguments, on_use)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": result})


def _json_part(text: str) -> str:
    start, end = text.find("{"), text.rfind("}")
    return text[start : end + 1] if 0 <= start < end else ""


def _validate[T: BaseModel](answer_type: type[T], text: str) -> T:
    """Some models write a nested object as a text that contains JSON. Accept that too."""
    try:
        return answer_type.model_validate_json(text)
    except ValidationError as error:
        nested = [item for item in error.errors() if isinstance(item["input"], str) and item["loc"]]
        if not nested:
            raise
        data = json.loads(text)
        for item in nested:
            try:
                value = json.loads(item["input"])
            except ValueError:
                continue
            if isinstance(value, dict | list):
                parent = data
                for key in item["loc"][:-1]:
                    parent = parent[key]
                parent[item["loc"][-1]] = value
        return answer_type.model_validate(data)


def _parse_answer[T: BaseModel](
    answer_type: type[T], text: str, check: Callable[[T], None]
) -> tuple[T | None, str]:
    try:
        answer = _validate(answer_type, text)
        check(answer)
        return answer, ""
    except ValidationError as error:
        problems = [
            f"{'.'.join(map(str, item['loc']))}: {item['msg']}" for item in error.errors()[:6]
        ]
        return None, "; ".join(problems)
    except Rejected as error:
        return None, str(error)


def _use_tool(
    available: dict[str, Tool], name: str, arguments: str, on_use: Callable[[str, str], None]
) -> str:
    tool = available.get(name)
    if tool is None:
        return f"There is no tool named {name}. Tools: {', '.join(available)}, submit"
    try:
        values = json.loads(arguments or "{}")
        if not isinstance(values, dict):
            raise ValueError("the arguments must be an object")
        values = {key: value for key, value in values.items() if key in tool.parameters}
        on_use(name, ", ".join(str(value)[:80] for value in values.values()))
        return tool.run(**values)[:MAX_RESULT_CHARS]
    except (ValueError, TypeError, AttributeError) as error:
        return f"Wrong arguments for {name}: {error}"
