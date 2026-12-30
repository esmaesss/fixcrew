"""Turn source files into searchable pieces: functions, classes, routes, buttons and calls."""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cache
from pathlib import PurePosixPath

import tree_sitter_css
import tree_sitter_html
import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

MAX_CHUNK_LINES = 80
GRAMMARS = {
    ".py": tree_sitter_python.language,
    ".js": tree_sitter_javascript.language,
    ".jsx": tree_sitter_javascript.language,
    ".mjs": tree_sitter_javascript.language,
    ".cjs": tree_sitter_javascript.language,
    ".ts": tree_sitter_typescript.language_typescript,
    ".tsx": tree_sitter_typescript.language_tsx,
    ".html": tree_sitter_html.language,
    ".htm": tree_sitter_html.language,
    ".jinja": tree_sitter_html.language,
    ".vue": tree_sitter_html.language,
    ".svelte": tree_sitter_html.language,
    ".css": tree_sitter_css.language,
}
SYMBOLS = {
    "function_definition": "function",
    "function_declaration": "function",
    "generator_function_declaration": "function",
    "method_definition": "method",
    "class_definition": "class",
    "class_declaration": "class",
    "abstract_class_declaration": "class",
    "interface_declaration": "interface",
    "type_alias_declaration": "type",
    "enum_declaration": "enum",
}
CLASSES = {"class", "interface"}
CALLS = {"call", "call_expression", "new_expression"}
UI_TAGS = {"button", "form", "input", "select", "textarea", "a", "dialog", "table", "nav"}


@dataclass(frozen=True)
class Symbol:
    name: str
    qualified: str
    kind: str
    path: str
    start: int
    end: int
    signature: str
    doc: str = ""
    params: tuple[str, ...] = ()
    returns: str = ""


@dataclass(frozen=True)
class Chunk:
    path: str
    start: int
    end: int
    name: str
    text: str


@dataclass(frozen=True)
class Fact:
    """Something worth knowing about the project: a call, a route or a UI element."""

    kind: str
    name: str
    path: str
    line: int
    detail: str = ""


@dataclass
class ParsedFile:
    symbols: list[Symbol] = field(default_factory=list)
    chunks: list[Chunk] = field(default_factory=list)
    facts: list[Fact] = field(default_factory=list)


@cache
def _language(suffix: str) -> Language:
    return Language(GRAMMARS[suffix]())


def _text(node: Node | None) -> str:
    return node.text.decode("utf-8", "replace") if node and node.text else ""


def _walk(node: Node) -> Iterator[Node]:
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(current.children))


def _signature(outer: Node, inner: Node) -> str:
    """Everything before the body, on one line."""
    body = inner.child_by_field_name("body")
    if inner.type == "variable_declarator":
        value = inner.child_by_field_name("value")
        body = value.child_by_field_name("body") if value else None
    source = outer.text or b""
    head = source[: body.start_byte - outer.start_byte] if body else source.split(b"\n")[0]
    return " ".join(head.decode("utf-8", "replace").split()).rstrip("{=> ").strip()[:600]


def _inputs_and_output(node: Node) -> tuple[tuple[str, ...], str]:
    value = node.child_by_field_name("value")
    target = value if value is not None else node
    parameters = target.child_by_field_name("parameters")
    if parameters is not None:
        items = [_text(item) for item in parameters.named_children if item.type != "comment"]
    else:  # An arrow function with one bare parameter: `x => x + 1`.
        items = [_text(target.child_by_field_name("parameter"))]
    params = tuple(
        " ".join(item.split()) for item in items if item and item not in ("self", "cls", "*", "/")
    )
    return params, _text(target.child_by_field_name("return_type")).lstrip(": ").strip()


def _docstring(node: Node, outer: Node) -> str:
    body = node.child_by_field_name("body")
    if body and body.type == "block" and body.named_children:
        first = body.named_children[0]
        if first.type == "expression_statement" and first.named_children:
            first = first.named_children[0]
        if first.type == "string":
            return _text(first).strip("\"' \n\t")[:1000]
    previous = outer.prev_named_sibling
    if previous and previous.type == "comment" and _text(previous).startswith("/**"):
        lines = [line.strip(" \t*/") for line in _text(previous).splitlines()]
        return "\n".join(line for line in lines if line)[:1000]
    return ""


def _is_function_variable(node: Node) -> bool:
    value = node.child_by_field_name("value")
    return value is not None and value.type in (
        "arrow_function",
        "function_expression",
        "function",
        "class",
    )


def _collect_symbols(path: str, root: Node) -> list[tuple[Symbol, Node]]:
    found: list[tuple[Symbol, Node]] = []

    def visit(node: Node, parents: tuple[str, ...], in_class: bool) -> None:
        kind = SYMBOLS.get(node.type)
        if node.type == "variable_declarator" and _is_function_variable(node):
            kind = "function"
        # Class fields such as `handle = () => {}`.
        if node.type in ("field_definition", "public_field_definition") and _is_function_variable(
            node
        ):
            kind = "method"
        if kind:
            name = _text(node.child_by_field_name("name") or node.child_by_field_name("property"))
            if name:
                outer = node
                if node.parent and (
                    node.parent.type in ("decorated_definition", "export_statement")
                    or (node.type == "variable_declarator" and len(node.parent.named_children) == 1)
                ):
                    outer = node.parent
                    if outer.parent and outer.parent.type == "export_statement":
                        outer = outer.parent
                params, returns = _inputs_and_output(node)
                symbol = Symbol(
                    name=name,
                    qualified=".".join((*parents, name)),
                    kind="method" if kind == "function" and in_class else kind,
                    path=path,
                    start=outer.start_point[0] + 1,
                    end=outer.end_point[0] + 1,
                    signature=_signature(outer, node),
                    doc=_docstring(node, outer),
                    params=params,
                    returns=returns,
                )
                found.append((symbol, outer))
                parents, in_class = (*parents, name), kind in CLASSES
        for child in node.named_children:
            visit(child, parents, in_class)

    visit(root, (), False)
    return found


def _windows(path: str, lines: list[str], start: int, end: int, name: str) -> Iterator[Chunk]:
    """Split a line range into pieces that are small enough to search."""
    for first in range(start, end + 1, MAX_CHUNK_LINES):
        last = min(first + MAX_CHUNK_LINES - 1, end)
        text = "\n".join(lines[first - 1 : last])
        if text.strip():
            yield Chunk(path, first, last, name, text)


def _code_chunks(path: str, lines: list[str], symbols: list[Symbol]) -> list[Chunk]:
    """One piece per function. Code outside functions is kept too, so nothing is lost."""
    leaves = [
        symbol
        for symbol in symbols
        if symbol.kind not in CLASSES
        and not any(
            other is not symbol
            and other.kind not in CLASSES
            and other.start <= symbol.start
            and symbol.end <= other.end
            for other in symbols
        )
    ]
    leaves.sort(key=lambda symbol: symbol.start)
    classes = [symbol for symbol in symbols if symbol.kind in CLASSES]

    def owner(line: int) -> str:
        inside = [item for item in classes if item.start <= line <= item.end]
        return max(inside, key=lambda item: item.start).qualified if inside else ""

    chunks: list[Chunk] = []
    position = 1
    for symbol in leaves:
        if symbol.start > position:
            chunks += _windows(path, lines, position, symbol.start - 1, owner(position))
        chunks += _windows(path, lines, max(symbol.start, position), symbol.end, symbol.qualified)
        position = max(position, symbol.end + 1)
    chunks += _windows(path, lines, position, len(lines), owner(position))
    return chunks


def _markdown_chunks(path: str, lines: list[str]) -> list[Chunk]:
    starts = [1]
    in_code = False
    for number, line in enumerate(lines, 1):
        in_code ^= line.lstrip().startswith("```")
        if not in_code and re.match(r"#{1,4} ", line) and number > 1:
            starts.append(number)
    chunks: list[Chunk] = []
    for start, following in zip(starts, [*starts[1:], len(lines) + 1], strict=True):
        title = lines[start - 1].lstrip("# ").strip() if lines else ""
        chunks += _windows(path, lines, start, following - 1, title[:100])
    return chunks


ROUTE_METHODS = {"get", "post", "put", "patch", "delete", "route", "websocket", "use", "all"}
DJANGO_ROUTES = {"path", "re_path", "url"}


def _string(node: Node | None) -> str | None:
    if node is not None and node.type in ("string", "template_string"):
        return _text(node).strip("rfb").strip("\"'`")
    return None


def _call_facts(path: str, node: Node) -> Iterator[Fact]:
    function = node.child_by_field_name("function") or node.child_by_field_name("constructor")
    if function is None:
        return
    full = _text(function)
    name = re.split(r"[.\s(]", full)[-1] if "(" not in full else full.rsplit(".", 1)[-1]
    line = node.start_point[0] + 1
    if re.fullmatch(r"[\w$#]+", name):
        yield Fact("call", name, path, line, full[:120])
    arguments = node.child_by_field_name("arguments")
    values = arguments.named_children if arguments else []
    first = _string(values[0]) if values else None
    if first is None:
        return
    is_route = name in ROUTE_METHODS and "." in full and first.startswith("/")
    if name in ("fetch",) and first.startswith(("/", "http")):
        yield Fact("request", first, path, line, "fetch")
    elif is_route and re.search(r"(app|router|api|bp|blueprint|server|routes?)\b", full, re.I):
        yield Fact("route", first, path, line, name.upper())
    elif name in DJANGO_ROUTES and path.endswith("urls.py"):
        yield Fact("route", "/" + first, path, line, "DJANGO")


def _inner_text(node: Node) -> str:
    parts = [_text(item) for item in _walk(node) if item.type in ("text", "jsx_text")]
    return " ".join(" ".join(parts).split())[:120]


def _ui_fact(path: str, node: Node) -> Fact | None:
    """Buttons, forms and inputs, with their label and what a click does."""
    tag_node = node
    if node.type in ("element", "jsx_element"):
        tag_node = node.named_children[0] if node.named_children else node
    if tag_node.type not in (
        "start_tag",
        "self_closing_tag",
        "jsx_opening_element",
        "jsx_self_closing_element",
    ):
        return None
    name_node = tag_node.child_by_field_name("name") or next(
        (item for item in tag_node.named_children if item.type == "tag_name"), None
    )
    tag = _text(name_node)
    kind = tag.lower() if tag.lower() in UI_TAGS else ""
    if not kind and re.search(r"(Button|Form|Input|Modal|Dialog|Link)$", tag):
        kind = re.search(r"(Button|Form|Input|Modal|Dialog|Link)$", tag)[1].lower()  # type: ignore[index]
    if not kind:
        return None
    attributes = [
        " ".join(_text(item).split())[:160]
        for item in tag_node.named_children
        if item.type in ("attribute", "jsx_attribute")
    ]
    keep = re.compile(
        r"^(@|v-on|on|id|name|type|href|action|method|aria-label|title|placeholder)", re.I
    )
    detail = " ".join(item for item in attributes if keep.match(item))
    return Fact(kind, _inner_text(node) or tag, path, node.start_point[0] + 1, detail[:400])


def _html_chunks(path: str, lines: list[str], root: Node) -> list[Chunk]:
    """Keep an element in one piece while it is small enough, otherwise split it."""
    cuts: list[int] = []

    def visit(node: Node) -> None:
        for child in node.named_children:
            start, end = child.start_point[0] + 1, child.end_point[0] + 1
            if end - start + 1 > MAX_CHUNK_LINES:
                cuts.append(start)
                visit(child)
            elif not cuts or end - cuts[-1] + 1 > MAX_CHUNK_LINES:
                cuts.append(start)

    visit(root)
    starts = sorted({1, *cuts})
    chunks: list[Chunk] = []
    for start, following in zip(starts, [*starts[1:], len(lines) + 1], strict=True):
        chunks += _windows(path, lines, start, following - 1, "")
    return chunks


def syntax_tree(path: str, text: str) -> Node:
    suffix = PurePosixPath(path).suffix.lower()
    return Parser(_language(suffix)).parse(text.encode("utf-8")).root_node


def has_syntax_error(path: str, text: str) -> bool:
    return syntax_tree(path, text).has_error


def parse_file(path: str, text: str) -> ParsedFile:
    lines = text.splitlines()
    suffix = PurePosixPath(path).suffix.lower()
    if suffix in (".md", ".mdx", ".rst"):
        return ParsedFile(chunks=_markdown_chunks(path, lines))
    if suffix not in GRAMMARS:
        return ParsedFile(chunks=list(_windows(path, lines, 1, len(lines), "")))

    root = syntax_tree(path, text)
    symbols = [symbol for symbol, _ in _collect_symbols(path, root)]
    facts: list[Fact] = []
    for node in _walk(root):
        if node.type in CALLS:
            facts += _call_facts(path, node)
        elif node.type in ("element", "jsx_element", "jsx_self_closing_element"):
            fact = _ui_fact(path, node)
            if fact:
                facts.append(fact)
    is_markup = suffix in (".html", ".htm", ".jinja", ".vue", ".svelte", ".css")
    chunks = _html_chunks(path, lines, root) if is_markup else _code_chunks(path, lines, symbols)
    return ParsedFile(symbols, chunks, facts)
