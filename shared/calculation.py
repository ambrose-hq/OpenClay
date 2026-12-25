"""Work out a number, a text or yes or no from other columns. Never run Python."""

import ast
import math
import re
from functools import lru_cache

from shared.http_column import PLACE, plain

LONGEST = 5000
ROOM = 1_000_000  # The most text to hold at once while working out one answer.
MARK = "zzcolumn"  # Stands in for a column while the formula is read.
MARKED = re.compile(MARK + r"(\d+)q")
AMOUNT = re.compile(r"-?[$€£₹]?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?%?")
FUNCTIONS = {  # The fewest and the most values each one takes.
    "IF": (2, 3),
    "FIRST": (1, 20),
    "ISBLANK": (1, 1),
    "ROUND": (1, 2),
    "MIN": (1, 20),
    "MAX": (1, 20),
    "SUM": (1, 20),
    "JOIN": (1, 20),
    "LOWER": (1, 1),
    "UPPER": (1, 1),
    "LEN": (1, 1),
    "CONTAINS": (2, 20),
    "REPLACE": (3, 3),
    "SPLIT": (3, 3),
}
MATHS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b if b else None,
}
ORDER = {
    ast.Lt: lambda a, b: a < b,
    ast.LtE: lambda a, b: a <= b,
    ast.Gt: lambda a, b: a > b,
    ast.GtE: lambda a, b: a >= b,
}
ALLOWED = (
    *(ast.Expression, ast.Name, ast.Load, ast.Constant, ast.List, ast.Call),
    *(ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.USub),
    *(ast.IfExp, ast.BinOp, ast.BitAnd, *MATHS),
    *(ast.Compare, ast.Eq, ast.NotEq, ast.In, ast.NotIn, *ORDER),
)


@lru_cache(maxsize=256)
def parse(formula):
    """The formula as a tree, and the columns it names in order."""
    names = []

    def mark(match):
        if match[1]:
            raise ValueError("Keys cannot be used in a formula")
        names.append(match[2])
        return f"{MARK}{len(names) - 1}q"

    text = PLACE.sub(mark, formula).strip().removeprefix("=").strip()
    try:
        tree = ast.parse(" ".join(text.split("\n")), mode="eval").body
    except (SyntaxError, RecursionError, ValueError, MemoryError):
        raise ValueError(
            "This formula cannot be read. Check the brackets and quotes, and use == to compare"
        ) from None
    nodes = list(ast.walk(tree))
    if len(nodes) > 300:
        raise ValueError("This formula is too long")
    called = {id(n.func) for n in nodes if isinstance(n, ast.Call)}
    for node in nodes:
        if isinstance(node, ast.keyword):
            raise ValueError("Use == to compare")
        if not isinstance(node, ALLOWED):
            raise ValueError("Use only the listed functions and + - * / &")
        if isinstance(node, ast.Constant) and type(node.value) not in (
            str,
            int,
            float,
            bool,
        ):
            raise ValueError("Use only text, numbers, true and false")
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            if not abs(node.value) <= 1e15:
                raise ValueError("Use smaller numbers")
        if isinstance(node, ast.Call):
            name = node.func.id.upper() if isinstance(node.func, ast.Name) else ""
            if name not in FUNCTIONS:
                raise ValueError(f"Unknown function {name}".strip())
            fewest, most = FUNCTIONS[name]
            if not fewest <= len(node.args) <= most:
                raise ValueError(f"{name} has the wrong number of values")
        # A person can type the text that stands in for a column. It must name one.
        typed = getattr(node, "id", getattr(node, "value", None))
        for position in MARKED.findall(typed) if isinstance(typed, str) else ():
            if not (len(position) < 5 and int(position) < len(names)):
                raise ValueError(f"A formula cannot contain {MARK}{position[:9]}q")
        if isinstance(node, ast.Name) and id(node) not in called:
            if not MARKED.fullmatch(node.id) and node.id.lower() not in ("true", "false"):
                raise ValueError(
                    f"Put quotes around the text {node.id[:50]}, or insert it as a column"
                )
    return tree, tuple(names)


def number(value):
    """A number from a number or from text such as 2,500 or $40. Otherwise nothing."""
    if type(value) in (int, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str) and len(value) < 40:
        text = value.strip()
        if AMOUNT.fullmatch(text):
            return tidy(float(re.sub(r"[^\d.-]", "", text)))
    return None


def tidy(value):
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        value = round(value, 10)  # Otherwise 0.1 + 0.2 is 0.30000000000000004.
        if value.is_integer() and abs(value) < 1e15:
            return int(value)
    return value if abs(value) < 1e300 else None


def written(value):
    """A value as text."""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, list):
        return ", ".join(written(v) for v in value)
    return plain(value)


def held(value):
    """About how much text a value holds."""
    if isinstance(value, list):
        return sum(map(held, value))
    return len(value) if isinstance(value, str) else 10


def short(text):
    return text if len(text) <= LONGEST else None


def same(a, b):
    first, second = number(a), number(b)
    if first is not None and second is not None:
        return first == second
    if isinstance(a, str) and isinstance(b, str):
        return a.strip().casefold() == b.strip().casefold()
    return type(a) is type(b) and a == b


def compare(op, a, b):
    if isinstance(op, ast.Eq | ast.NotEq) and "" in (a, b):
        # In a spreadsheet, x == "" asks whether x is blank.
        blank = all(v is None or v == "" for v in (a, b))
        return blank == isinstance(op, ast.Eq)
    if a is None or b is None:
        return None
    if isinstance(op, ast.Eq | ast.NotEq):
        return same(a, b) == isinstance(op, ast.Eq)
    if isinstance(op, ast.In | ast.NotIn):
        return has(b, a) == isinstance(op, ast.In)
    first, second = number(a), number(b)
    if first is None or second is None:
        # Dates are kept as 2026-01-31, so their order as text is right.
        if not (isinstance(a, str) and isinstance(b, str)) or (first, second) != (None, None):
            return None
        first, second = a.casefold(), b.casefold()
    return ORDER[type(op)](first, second)


def has(whole, part):
    if isinstance(whole, list):
        return any(same(item, part) for item in whole)
    return written(part).casefold() in written(whole).casefold()


def call(name, args):
    """Every function here needs all its values. A blank one leaves the row blank."""
    if any(a is None for a in args):
        return None
    if held(args) > ROOM:
        return None
    first = args[0]
    if name in ("SUM", "MIN", "MAX"):
        parts = [
            number(x) for a in args for x in (a if isinstance(a, list) else [a])
        ]
        if not parts or None in parts:
            return None
        return tidy({"SUM": sum, "MIN": min, "MAX": max}[name](parts))
    if name == "ROUND":
        value, places = number(first), number(args[1]) if len(args) > 1 else 0
        if value is None or places not in range(-9, 11):
            return None
        # Halves go away from zero, as in a spreadsheet.
        scale = 10**places
        size = math.floor(abs(value) * scale + 0.5 + 1e-9) / scale
        return tidy(float(math.copysign(size, value)))
    if name == "LEN":
        return len(first if isinstance(first, list) else written(first))
    if name == "CONTAINS":
        return any(has(first, part) for part in args[1:])
    texts = [written(a) for a in args]
    if name == "JOIN":
        return short("".join(texts))
    if name == "LOWER":
        return texts[0].lower()
    if name == "UPPER":
        return short(texts[0].upper())
    if name == "REPLACE":
        whole, old, new = texts
        if not old or len(whole) + whole.count(old) * len(new) > 4 * LONGEST:
            return None
        return short(whole.replace(old, new))
    # SPLIT: part 1 is the first, and part -1 the last.
    place = number(args[2])
    parts = texts[0].split(texts[1]) if texts[1] else []
    if type(place) is not int or not 1 <= abs(place) <= len(parts):
        return None
    return parts[place - 1 if place > 0 else place].strip()


def calculate(formula, values):
    """The answer, or nothing when a value it needs is blank or does not fit."""
    tree, names = parse(formula)

    def column(position):
        value = values.get(names[int(position)])
        if value in ("", [], {}) or isinstance(value, str) and not value.strip():
            return None
        return value

    def read(node):
        match node:
            case ast.Constant(value=str(text)):
                gaps = [column(n) for n in MARKED.findall(text)]
                if None in gaps or held(gaps) > ROOM:
                    return None
                return MARKED.sub(lambda m: written(column(m[1])), text)
            case ast.Constant(value=v):
                return v
            case ast.Name(id=name):
                if found := MARKED.fullmatch(name):
                    return column(found[1])
                return name.lower() == "true"
            case ast.List(elts=items):
                parts = [read(item) for item in items]
                return None if None in parts or held(parts) > ROOM else parts
            case ast.UnaryOp(op=ast.Not(), operand=item):
                value = read(item)
                return not value if isinstance(value, bool) else None
            case ast.UnaryOp(operand=item):
                value = number(read(item))
                return None if value is None else -value
            case ast.BoolOp(op=op, values=items):
                decisive = isinstance(op, ast.Or)
                parts = [read(item) for item in items]
                if any(p is decisive for p in parts):
                    return decisive
                return not decisive if all(isinstance(p, bool) for p in parts) else None
            case ast.Compare(left=first, ops=ops, comparators=others):
                sides = [read(first), *map(read, others)]
                parts = [compare(op, a, b) for op, a, b in zip(ops, sides, sides[1:])]
                return False if False in parts else None if None in parts else True
            case ast.IfExp(test=test, body=yes, orelse=no):
                test = read(test)
                return read(yes if test else no) if isinstance(test, bool) else None
            case ast.BinOp(left=a, op=ast.BitAnd(), right=b):
                return call("JOIN", [read(a), read(b)])
            case ast.BinOp(left=a, op=op, right=b):
                a, b = number(read(a)), number(read(b))
                if a is None or b is None:
                    return None
                value = MATHS[type(op)](a, b)
                return None if value is None else tidy(value)
            case ast.Call(func=ast.Name(id=name), args=args):
                name = name.upper()
                if name == "IF":
                    test = read(args[0])
                    if not isinstance(test, bool):
                        return None
                    if test:
                        return read(args[1])
                    return read(args[2]) if len(args) > 2 else None
                if name == "FIRST":
                    found = (read(arg) for arg in args)
                    return next((v for v in found if v is not None), None)
                if name == "ISBLANK":
                    return read(args[0]) is None
                return call(name, [read(arg) for arg in args])
        raise ValueError("Unsupported formula")

    try:
        return read(tree)
    except (OverflowError, RecursionError):
        return None


def answer(spec, values):
    """The answer in the kind of value the column holds."""
    value = calculate(spec["calculation"], values)
    if value is None:
        return None
    if spec["value_type"] == "number":
        return number(value)
    if spec["value_type"] == "bool":
        return value if isinstance(value, bool) else None
    text = written(value).strip().replace("\x00", "")
    return short(text) if text else None
