"""A small comparison language. Never evaluate executable Python from a recipe."""

import ast
import operator
from functools import lru_cache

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


def formula_value(formula, values):
    def read(node):
        match node:
            case ast.Name(id=name):
                return values[name]
            case ast.List(elts=items):
                return [read(item) for item in items]
            case ast.Constant(value=v):
                return v
            case ast.UnaryOp(op=ast.Not(), operand=item):
                return not read(item)
            case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=v)) if type(
                v
            ) in (int, float):
                return -v
            case ast.BoolOp(op=op, values=items):
                return (all if isinstance(op, ast.And) else any)(read(x) for x in items)
            case ast.Compare(left=first, ops=ops, comparators=others):
                previous = read(first)
                for op, other in zip(ops, others, strict=True):
                    value = read(other)
                    if not OPS[type(op)](previous, value):
                        return False
                    previous = value
                return True
        raise ValueError("Unsupported formula")

    return bool(read(parse(formula)[0]))
