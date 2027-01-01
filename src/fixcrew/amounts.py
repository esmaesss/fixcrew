"""Find amounts that a change writes in the wrong unit, such as 150_000 cents for 150.00.

Models overlook this: the new test usually has the same mistake. So a model only copies what it
reads (100.00 is `10_000` in this code), and everything is calculated here. Only a slip of a whole
unit is called wrong, because "2 more expensive" rightly leads to other numbers than 2.
"""

import ast
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from fractions import Fraction
from pathlib import PurePosixPath
from typing import Any, Literal

from tree_sitter import Node

from fixcrew.models import Amount
from fixcrew.parsing import syntax_tree

NUMBER = re.compile(r"\d[\d_.,]*")
PLAIN = re.compile(r"\d[\d_]*(?:\.\d+)?")
IN_DATA = re.compile(r"(?<![\w.])\d[\d_]*(?:\.\d+)?(?![\w.])")
SCRIPTS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")
DATA = (".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".sql")
# Words of one kind can be converted into each other.
UNITS = {
    "time": [
        (r"saniye\w*|sn|seconds?|secs?", 1),
        (r"dakika\w*|dk|minutes?|mins?", 60),
        (r"saat\w*|hours?", 3600),
        (r"gün\w*|days?", 86_400),
    ],
    "size": [
        (r"kb|kib", 1024),
        (r"mb|mib|megabayt\w*|megabytes?", 1024**2),
        (r"gb|gib|gigabayt\w*|gigabytes?", 1024**3),
    ],
    "money": [
        (r"kuruş\w*|kurus|cents?|¢", 1),
        (r"tl|lira\w*|try|₺|\$|dollars?|dolar\w*|usd|€|euros?|avro\w*|eur", 100),
    ],
    "percent": [(r"%|yüzde\w*|percent|pct", 1)],
}
SLIPS = {
    "": [Fraction(10) ** power for power in range(1, 7)],
    "time": [Fraction(factor) for factor in (24, 60, 1440, 3600, 86_400)],
    "size": [Fraction(1024) ** power for power in range(1, 4)],
}


@dataclass(frozen=True)
class Checked:
    """`wrong_unit` stops a change. `unknown` is left to the person."""

    amount: Amount
    result: Literal["right", "wrong_unit", "unknown"]
    written: str = ""  # The number in the code.


def has_numbers(text: str) -> bool:
    return bool(NUMBER.search(text))


def read_number(text: str) -> Fraction | None:
    """The first number as people write it: 1.500, 150,00 and 15_000 are all understood."""
    found = NUMBER.search(text)
    if not found:
        return None
    digits = found[0].strip(".,_").replace("_", "")
    if "," in digits and "." in digits:
        last = max(digits.rfind(","), digits.rfind("."))
        digits = f"{re.sub('[.,]', '', digits[:last])}.{digits[last + 1 :]}"
    elif re.fullmatch(r"[1-9]\d{0,2}([.,]\d{3})+", digits):
        digits = re.sub("[.,]", "", digits)
    else:
        digits = digits.replace(",", ".")
    return _fraction(digits)


def _fraction(digits: str) -> Fraction | None:
    try:
        return Fraction(digits.replace("_", ""))
    except (ValueError, ZeroDivisionError):
        return None


def _unit(text: str) -> tuple[str, int] | None:
    for kind, words in UNITS.items():
        for pattern, size in words:
            if re.search(rf"(?<![^\W\d_])(?:{pattern})(?![^\W\d_])", text.lower()):
                return kind, size
    return None


def expected(amount: Amount) -> Fraction | None:
    """The number that stands for the amount in this code. None if nothing shows it."""
    asked, known = read_number(amount.asked), read_number(amount.known)
    in_code = _fraction(amount.known_in_code) if PLAIN.fullmatch(amount.known_in_code) else None
    if not asked or not known or not in_code:
        return None
    units = _unit(amount.asked), _unit(amount.known)
    if units[0] and units[1]:
        if units[0][0] != units[1][0]:
            return None
        asked, known = asked * units[0][1], known * units[1][1]
    elif (one := units[0] or units[1]) and one != ("money", 100):
        return None  # 15 percent and 0.2, or 2 hours and 30. Only 150 and 100.00 TL is clear.
    return asked * in_code / known


def unit_missing(amount: Amount) -> bool:
    """Only one of the two says its unit, so they cannot be compared."""
    asked, known = _unit(amount.asked), _unit(amount.known)
    return bool(amount.known) and (asked is None) != (known is None) and expected(amount) is None


def _is_sure(amount: Amount) -> bool:
    """`500 is 500 in this code` is a fact for counted things, but for 5.00 it is a misreading."""
    same = read_number(amount.known) == read_number(amount.known_in_code)
    return not same or bool(_unit(amount.asked) and _unit(amount.known))


def as_code(amount: Amount, value: Fraction) -> str:
    """Write the number as the code writes the known one."""
    if value.denominator != 1:
        return f"{float(value):.10g}"
    if re.fullmatch(r"\d+\.\d+", amount.known_in_code):
        return f"{float(value):.{len(amount.known_in_code.split('.')[1])}f}"
    return f"{value.numerator:_}" if "_" in amount.known_in_code else str(value.numerator)


def trusted(
    amounts: Iterable[Amount], request: str, code: Iterable[tuple[str, str]]
) -> list[Amount]:
    """Drop what the request does not contain, and examples that the code does not contain."""
    asked = {read_number(found) for found in NUMBER.findall(request)}
    there = {number for path, text in code for number in numbers_in(path, text)}
    result: dict[Any, Amount] = {}  # 150 and 150,00 are one amount.
    for amount in amounts:
        known = _fraction(amount.known_in_code) if PLAIN.fullmatch(amount.known_in_code) else None
        if read_number(amount.asked) not in asked:
            continue
        if known not in there:
            amount = amount.model_copy(update={"known": "", "known_in_code": ""})
        same = read_number(amount.asked), _unit(amount.asked)
        if same not in result or not result[same].known:
            result[same] = amount
    return list(result.values())


def facts(amounts: Iterable[Amount]) -> str:
    """What the program has calculated, for the prompts."""
    lines = [
        f"- {amount.known} is {amount.known_in_code} in this code, so {amount.asked} is "
        f"{as_code(amount, value)}."
        for amount in amounts
        if (value := expected(amount)) is not None and _is_sure(amount)
    ]
    if not lines:
        return ""
    return (
        "\n\nUnits, calculated by the program. Code and tests that write one of these amounts in "
        "another unit are wrong:\n" + "\n".join(lines)
    )


def numbers_in(path: str, text: str) -> Counter[Fraction]:
    """The numbers of a file that mean something to the program: no comments, no sentences."""
    suffix = PurePosixPath(path).suffix.lower()
    try:
        if suffix == ".py":
            return Counter(_python(ast.parse(text)))
        if suffix in SCRIPTS:
            return Counter(_script(syntax_tree(path, text)))
    except (SyntaxError, ValueError, RecursionError):
        return Counter()
    if suffix in DATA:
        text = re.sub(r"(?m)(^|\s)(#|--|;).*$", "", text)
        return Counter(value for item in IN_DATA.findall(text) if (value := _fraction(item)))
    return Counter()


def _python(tree: ast.AST) -> Iterator[Fraction]:
    if (value := _python_value(tree)) is not None:
        yield value
    for child in ast.iter_child_nodes(tree):
        # `price * 90 // 100` and `150 * CENTS`: alone, such a number is no amount.
        if isinstance(tree, ast.BinOp) and isinstance(tree.op, ast.Mult | ast.Div | ast.FloorDiv):
            whole = _python_value(tree) is not None
            if not whole and _python_value(child) is not None:
                continue
        yield from _python(child)


def _python_value(node: ast.AST) -> Fraction | None:
    """The value of a number, or of a calculation with nothing but numbers."""
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool):
            return None
        if isinstance(node.value, int | float):
            return _fraction(repr(node.value))
        if isinstance(node.value, str) and PLAIN.fullmatch(node.value):
            return _fraction(node.value)
        return None
    if isinstance(node, ast.BinOp):
        signs = {ast.Mult: "*", ast.Div: "/", ast.Add: "+", ast.Sub: "-"}
        return _calculate(
            _python_value(node.left), signs.get(type(node.op), ""), _python_value(node.right)
        )
    return None


def _calculate(left: Fraction | None, sign: str, right: Fraction | None) -> Fraction | None:
    if left is None or right is None:
        return None
    if sign == "/":
        return left / right if right else None
    results = {"*": left * right, "+": left + right, "-": left - right}
    return results.get(sign)


def _script(node: Node) -> Iterator[Fraction]:
    value = _script_value(node)
    if value is not None:
        yield value
    sign = node.child_by_field_name("operator") if node.type == "binary_expression" else None
    for child in node.named_children:
        scales = sign is not None and sign.type in ("*", "/") and value is None
        if scales and _script_value(child) is not None:
            continue
        yield from _script(child)


def _script_value(node: Node) -> Fraction | None:
    text = (node.text or b"").decode()
    if node.type == "number" and PLAIN.fullmatch(text):
        return _fraction(text)
    if node.type == "string" and PLAIN.fullmatch(text[1:-1]):
        return _fraction(text[1:-1])
    if node.type == "parenthesized_expression" and len(node.named_children) == 1:
        return _script_value(node.named_children[0])
    if node.type == "binary_expression":
        left, sign, right = (
            node.child_by_field_name(name) for name in ("left", "operator", "right")
        )
        if left and sign and right:
            return _calculate(_script_value(left), sign.type, _script_value(right))
    return None


def check_amounts(amounts: list[Amount], files: Iterable[tuple[str, str, str]]) -> list[Checked]:
    """Compare the amounts with the numbers of each changed file (path, before, after)."""
    old: Counter[Fraction] = Counter()
    now: Counter[Fraction] = Counter()
    for path, before, after in files:
        old += numbers_in(path, before)
        now += numbers_in(path, after)
    new = set(now - old)
    asked = [read_number(amount.asked) for amount in amounts]
    wanted = [expected(amount) for amount in amounts]
    checked = []
    for place, (amount, value) in enumerate(zip(amounts, wanted, strict=True)):
        if value is None:
            checked.append(Checked(amount, "unknown"))
            continue
        rest = 1 - value  # 10 percent off is also written as `* 0.9`.
        if value in new or (0 < value < 1 and rest in new) or (not new and value in now):
            checked.append(Checked(amount, "right", as_code(amount, value)))
            continue
        # The 10 of `10 pieces` is no mistake for the 0.1 of `10 percent`.
        others = {*wanted, *asked[:place], *asked[place + 1 :]} if len(amounts) > 1 else set()
        unit = _unit(amount.asked)
        slips = SLIPS[""] + (SLIPS.get(unit[0], []) if unit else [])
        wrong = [
            number
            for number in sorted(new - others, reverse=True)
            if number > 0
            and number != 1
            and any(abs(max(number / value, value / number) / slip - 1) < 0.001 for slip in slips)
        ]
        if wrong and _is_sure(amount):
            whole = f"{wrong[0].numerator:_}" if "_" in amount.known_in_code else str(wrong[0])
            written = whole if wrong[0].denominator == 1 else f"{float(wrong[0]):.10g}"
            checked.append(Checked(amount, "wrong_unit", written))
        else:
            checked.append(Checked(amount, "unknown"))
    return checked


def complaint(checked: Checked) -> str:
    amount, value = checked.amount, expected(checked.amount)
    assert value is not None
    return (
        f"{amount.asked} has the wrong unit: the change writes {checked.written}, but "
        f"{amount.known} is {amount.known_in_code} in this code, so {amount.asked} is "
        f"{as_code(amount, value)}"
    )
