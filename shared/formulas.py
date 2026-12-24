"""A small comparison language. Never evaluate executable Python from a recipe."""

import ast
import operator
from functools import lru_cache

from shared.calculation import answer

OPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
}


@lru_cache(maxsize=256)
def parse(formula):
    try:
        tree = ast.parse(formula.strip(), mode="eval")
    except (SyntaxError, RecursionError, ValueError):
        raise ValueError("Invalid formula") from None
    nodes = list(ast.walk(tree))
    allowed = (
        ast.Expression,
        ast.Compare,
        ast.Name,
        ast.Load,
        ast.Constant,
        ast.List,
        ast.And,
        ast.Or,
        ast.BoolOp,
        ast.UnaryOp,
        ast.Not,
        ast.USub,
        *OPS,
    )
    if len(nodes) > 100 or any(not isinstance(node, allowed) for node in nodes):
        raise ValueError("Use comparisons, lists, and, or and not")
    return tree.body, {n.id for n in nodes if isinstance(n, ast.Name)}


def formula_value(formula, values) -> bool | None:
    """Return None if missing facts can still change the answer."""

    def read(node):
        match node:
            case ast.Name(id=name):
                return values.get(name)
            case ast.List(elts=items):
                parts = [read(item) for item in items]
                return None if any(item is None for item in parts) else parts
            case ast.Constant(value=v):
                return v
            case ast.UnaryOp(op=ast.Not(), operand=item):
                value = read(item)
                return None if value is None else not value
            case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=v)) if type(
                v
            ) in (int, float):
                return -v
            case ast.BoolOp(op=op, values=items):
                decisive = isinstance(op, ast.Or)
                unknown = False
                for item in items:
                    value = read(item)
                    if value is None:
                        unknown = True
                    elif bool(value) == decisive:
                        return decisive
                return None if unknown else not decisive
            case ast.Compare(left=first, ops=ops, comparators=others):
                previous = read(first)
                unknown = False
                for op, other in zip(ops, others, strict=True):
                    value = read(other)
                    if previous is None or value is None:
                        unknown = True
                    elif not OPS[type(op)](previous, value):
                        return False
                    previous = value
                return None if unknown else True
        raise ValueError("Unsupported formula")

    result = read(parse(formula)[0])
    return None if result is None else bool(result)


def partial_answer(spec, params, facts):
    """Only a deterministic formula can settle a row with absent dependencies."""
    if "calculation" in spec:
        return answer(spec, facts)
    if "formula" in spec:
        try:
            return formula_value(spec["formula"], {**facts, **params})
        except (ValueError, TypeError):
            pass
    return None
