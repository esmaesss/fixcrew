"""Find single tests in a file, and check that nothing else in it was changed.

A person allows `/fix-tests` to change the tests that are in the way of a request, and no others.
Whether a model kept to that is worked out here from the text of the files.
"""

import ast
import re
from collections.abc import Collection, Iterator
from pathlib import Path, PurePosixPath

from tree_sitter import Node

from fixcrew.models import FileEdit
from fixcrew.parsing import syntax_tree
from fixcrew.reader import RepoReader

Spans = dict[str, list[tuple[int, int]]]
ASSERTION = re.compile(rb"\bassert|\bexpect\s*\(|\braises\b|\bwarns\b|\.should\b|\bfail\(")


def locate(name: str) -> tuple[str, str]:
    """The file and the test that a name in the test results stands for, without parameters."""
    path, _, rest = name.partition("::")
    if not path.endswith(".py"):
        return path, rest  # Jest and Vitest: the titles of all groups and of the test.
    # Parameters can contain `::` themselves, so they go first.
    group, _, test = rest.partition("[")[0].rpartition("::")
    parts = group.split(".")
    stem = PurePosixPath(path).stem
    # The middle part is `tests.test_shop.TestCart`. Only the classes matter. A test inherited from
    # another file names that file's module, so it stays whole and is found nowhere.
    classes = (
        parts[len(parts) - parts[::-1].index(stem) :] if stem in parts else parts if group else []
    )
    return path, ".".join([*classes, test])


def same_tests(names: Collection[str]) -> list[str]:
    """One name for each test, however many parameters it ran with."""
    first: dict[tuple[str, str], str] = {}
    for name in names:
        first.setdefault(locate(name), name)
    return list(first.values())


def find_tests(path: str, text: str) -> Spans:
    """Where each test is, in bytes. Tests whose name is built while they run are left out."""
    try:
        found = _python(text)[0] if path.endswith(".py") else _script(path, text)[0]
    except (SyntaxError, ValueError):
        return {}
    spans: Spans = {}
    for name, start, end in found:
        spans.setdefault(name, []).append((start, end))
    return spans


def _python(text: str) -> tuple[list[tuple[str, int, int]], list[tuple[int, int]]]:
    """The tests and the imports at the top level."""
    starts = [0]
    for line in text.encode().splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    tests, imports = [], []

    def lines(node: ast.stmt) -> tuple[int, int]:
        decorators = getattr(node, "decorator_list", [])
        first = min([node.lineno, *(item.lineno for item in decorators)])
        return starts[first - 1], starts[node.end_lineno or node.lineno]

    def visit(body: list[ast.stmt], prefix: str) -> None:
        for node in body:
            if isinstance(node, ast.ClassDef):
                visit(node.body, f"{prefix}{node.name}.")
            elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                if node.name.startswith("test"):
                    tests.append((prefix + node.name, *lines(node)))
            elif isinstance(node, ast.Import | ast.ImportFrom) and not prefix:
                imports.append(lines(node))

    visit(ast.parse(text).body, "")
    return tests, imports


def _script(path: str, text: str) -> tuple[list[tuple[str, int, int]], list[tuple[int, int]]]:
    root = syntax_tree(path, text)
    tests = []

    def title(call: Node) -> tuple[str, str] | None:
        """`it("adds")` becomes ("it", "adds"). None for every other call."""
        function, arguments = (call.child_by_field_name(n) for n in ("function", "arguments"))
        if function is None or arguments is None or not arguments.named_children:
            return None
        kind = (function.text or b"").decode().split(".")[0]
        first = arguments.named_children[0]
        if kind not in ("describe", "it", "test") or first.type not in (
            "string",
            "template_string",
        ):
            return None
        words = (first.text or b"").decode()[1:-1]
        return None if "${" in words or "\\" in words else (kind, words)

    def visit(node: Node, groups: tuple[str, ...]) -> Iterator[tuple[str, int, int]]:
        found = title(node) if node.type == "call_expression" else None
        if found and found[0] != "describe":
            whole = (
                node.parent if node.parent and node.parent.type == "expression_statement" else node
            )
            yield " ".join([*groups, found[1]]), whole.start_byte, whole.end_byte
            return
        for child in node.children:
            yield from visit(child, (*groups, found[1]) if found else groups)

    tests = list(visit(root, ()))
    imports = [
        (node.start_byte, node.end_byte)
        for node in root.children
        if node.type == "import_statement"
        or (node.type.endswith("_declaration") and b"require(" in (node.text or b""))
    ]
    return tests, imports


def _without(text: str, spans: Collection[tuple[int, int]]) -> str:
    data = text.encode()
    for start, end in sorted(spans, reverse=True):
        data = data[:start] + data[end:]
    return data.decode()


def _rest(path: str, text: str, tests: Collection[str]) -> list[str]:
    """Everything except these tests, the imports and empty lines."""
    imports = (_python(text) if path.endswith(".py") else _script(path, text))[1]
    spans = [
        span for name, found in find_tests(path, text).items() if name in tests for span in found
    ]
    return [
        line.rstrip() for line in _without(text, [*spans, *imports]).splitlines() if line.strip()
    ]


def not_found(root: Path, names: Collection[str]) -> list[str]:
    """The tests whose lines cannot be told, so nobody could check a change of them."""
    missing = []
    for name in names:
        path, test = locate(name)
        file = root / path
        text = file.read_bytes().decode("utf-8", "replace") if file.is_file() else ""
        if test not in find_tests(path, text):
            missing.append(name)
    return missing


def remove_tests(path: str, text: str, tests: Collection[str]) -> str | None:
    """The file without these tests, or None if no test is left in it."""
    found = find_tests(path, text)
    if set(found) <= set(tests):
        return None
    return _without(text, [span for name in tests for span in found.get(name, [])])


def _own_name(path: str, text: str, test: str) -> tuple[int, int]:
    """Where the definition of a test says its name, in bytes, without its class or groups."""
    spans = find_tests(path, text).get(test, [])
    if len(spans) != 1:
        raise ValueError(f"cannot tell which lines belong to {test}")
    start, end = spans[0]
    body = text.encode()[start:end]
    if path.endswith(".py"):
        name = re.escape(test.rpartition(".")[2].encode())
        found = re.search(rb"^\s*(?:async\s+)?def\s+(" + name + rb")\s*\(", body, re.M)
    else:
        found = re.match(rb"""\w+(?:\.\w+)*\s*\(\s*["'`]([^"'`\\\n]+)["'`]""", body)
    if not found:
        raise ValueError(f"cannot tell where the name of {test} is written")
    return start + found.start(1), start + found.end(1)


def own_name(path: str, text: str, test: str) -> str:
    start, end = _own_name(path, text, test)
    return text.encode()[start:end].decode()


def rename_test(path: str, text: str, test: str, title: str) -> tuple[str, str]:
    """Give one test a new name. Returns the text and how `find_tests` calls the test now.

    Only the definition changes. Raise ValueError if the new name cannot be used.
    """
    start, end = _own_name(path, text, test)
    data = text.encode()
    old = data[start:end].decode()
    if path.endswith(".py"):
        if not (title.isidentifier() and title.startswith("test")):
            raise ValueError(f"{title!r} is no name for a test: it must start with test")
        if len(re.findall(rf"\b{re.escape(old)}\b", text)) != 1:
            raise ValueError(f"{old} is also used in another place of {path}")
    elif title != title.strip() or not title or re.search(r"[\"'`\\\n]|\$\{", title):
        raise ValueError(f"{title!r} must be one line without quotes")
    new = test[: len(test) - len(old)] + title
    if new in find_tests(path, text):
        raise ValueError(f"there is already a test named {new}")
    return (data[:start] + title.encode() + data[end:]).decode(), new


def renamed_result(name: str, new: str) -> str:
    """How the results call the test `name` after it was renamed to `new`, as in `find_tests`."""
    path, _, rest = name.partition("::")
    if not path.endswith(".py"):
        return f"{path}::{new}"
    group, colons, _ = rest.partition("[")[0].rpartition("::")
    return f"{path}::{group}{colons}{new.rpartition('.')[2]}"


def used_by(reader: RepoReader, path: str, test: str) -> str:
    """A place in another file that names this test, such as a snapshot or an import.

    Another test with the same name does not count.
    """
    python = path.endswith(".py")
    word = test.rpartition(".")[2] if python else test
    whole = (
        re.compile(rf"(?<!def )\b{re.escape(word)}\b") if python else re.compile(re.escape(word))
    )
    for found in reader.search([word], limit=1000):
        if found.path != path and whole.search(found.text):
            return f"{found.path}:{found.line}"
    return ""


def problem_with(
    edit: FileEdit, before: str, allowed: Collection[str], deleted: Collection[str]
) -> str:
    """Why this edit of a test file is not allowed, or an empty string.

    Only the tests in `allowed` and the imports may change. If they are all the tests of the file,
    its helpers may change too. Only the tests in `deleted` may disappear.
    """
    path = edit.path
    old, new = find_tests(path, before), find_tests(path, edit.new_text or "")
    if unknown := set(allowed) - set(old):
        return f"{path}: cannot tell which lines belong to {_names(unknown)}"
    if added := set(new) - set(old):
        return f"{path}: tests must not be added or renamed here: {_names(added)}"
    gone = set(old) - set(new)
    if gone != set(deleted):
        wrong = _names(gone ^ set(deleted))
        return f"{path}: deleted without saying so, or the other way round: {wrong}"
    if gone - set(allowed):
        return f"{path}: may not be deleted: {_names(gone - set(allowed))}"
    if edit.new_text is None:
        return ""
    for name in set(allowed) - gone:
        if _asserts(before, old[name]) and not _asserts(edit.new_text, new[name]):
            return f"{path}: {name} does not check anything any more"
    if set(old) <= set(allowed):
        return ""
    if _rest(path, before, allowed) != _rest(path, edit.new_text, allowed):
        return (
            f"{path}: only {_names(allowed)} and the imports may change, nothing else in the file"
        )
    return ""


def _asserts(text: str, spans: list[tuple[int, int]]) -> bool:
    data = text.encode()
    return any(ASSERTION.search(data[start:end]) for start, end in spans)


def _names(names: Collection[str]) -> str:
    return ", ".join(sorted(names)[:10])
