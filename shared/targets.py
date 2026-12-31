"""Exact single-threshold alternatives. Only replay stored numeric facts."""

import ast
import math
from collections import defaultdict
from decimal import Decimal
from functools import cached_property

from sqlalchemy import func, select

from shared.contact_checks import options_price
from shared.credentials import READERS, SEARCHERS
from shared.formulas import formula_value
from shared.models import ProviderKey, ResponseCache
from shared.provider_runtime import ProviderError
from shared.providers import FINDERS, usable_finders, usable_sources


def thresholds(formula, params):
    tree = ast.parse(formula.strip(), mode="eval")
    names = [n.id for n in ast.walk(tree) if isinstance(n, ast.Name)]
    placeholder = "trial_threshold"
    while placeholder in names or placeholder in params:
        placeholder += "_"
    for test in ast.walk(tree):
        if not isinstance(test, ast.Compare):
            continue
        parts = [test.left, *test.comparators]
        for i, op in enumerate(test.ops):
            if not isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
                continue
            for fact, bound in (parts[i : i + 2], parts[i : i + 2][::-1]):
                if not isinstance(fact, ast.Name) or fact.id in params:
                    continue
                if isinstance(bound, ast.Name):
                    name = bound.id
                    if (
                        names.count(name) != 1
                        or (i > 0 and bound is parts[i])
                        or (i + 1 < len(test.ops) and bound is parts[i + 1])
                    ):
                        continue
                    value = params.get(name)
                    trial = formula
                else:
                    try:
                        value = ast.literal_eval(bound)
                    except (ValueError, TypeError):
                        continue
                    name = placeholder
                    if bound.lineno != bound.end_lineno:
                        continue
                    start, end = bound.col_offset, bound.end_col_offset
                    lines = formula.strip().splitlines(keepends=True)
                    line = lines[bound.lineno - 1].encode()
                    lines[bound.lineno - 1] = (
                        line[:start] + name.encode() + line[end:]
                    ).decode()
                    trial = "".join(lines)
                if type(value) in (int, float):
                    yield fact.id, name, value, trial, name == placeholder


def crossings(spec, params, details):
    if "formula" not in spec:
        return
    for fact, name, current, trial, literal in thresholds(spec["formula"], params):
        events = {-1: defaultdict(list), 1: defaultdict(list)}
        for row in details:
            observed = row["facts"].get(fact)
            if (
                row["missing"]
                or row["mode"] == "correction"
                or type(observed) not in (int, float)
            ):
                continue
            context = {**params, **row["facts"]}

            # Without an answer that nobody can give, the row does not qualify.
            unknown = False if row["unanswered"] else None
            after = unknown if row["after"] is None else row["after"]

            def at(n, trial=trial, context=context, name=name, unknown=unknown):
                result = formula_value(trial, {**context, name: n})
                return unknown if result is None else result

            left, right = at(-math.inf), at(math.inf)
            if left is None or right is None or left == right:
                continue
            exact = at(observed)
            direction = 1 if after == left else -1
            edge = observed
            if exact == after:
                edge = (
                    observed + direction
                    if type(observed) is int and type(current) is int
                    else math.nextafter(observed, math.inf * direction)
                )
            if math.isfinite(edge):
                events[direction][edge].append((row["row_id"], not after))
        yield (
            {
                "fact": fact,
                "parameter": None if literal else name,
                "current": current,
                "formula": trial,
                "variable": name,
            },
            events,
        )


class ResearchPrices:
    """Request-local estimates for runs and previews. Never contact a provider."""

    def __init__(self, db, meter):
        self.db = db
        self.meter = meter

    @cached_property
    def model_rates(self):
        return dict(
            self.db.execute(
                select(ResponseCache.provider, func.avg(ResponseCache.cost)).group_by(
                    ResponseCache.provider
                )
            ).all()
        )

    @cached_property
    def search_cost(self):
        keys = self.db.scalars(
            select(ProviderKey.provider).where(ProviderKey.provider.in_(SEARCHERS))
        ).all()
        if not keys:
            return None
        try:
            return sum(self.meter.price(name) for name in keys)
        except ProviderError:
            return None

    @cached_property
    def saved(self):
        return set(self.db.scalars(select(ProviderKey.provider)))

    def model_cost(self, provider, model):
        return self.model_rates[provider]

    def estimate(self, specs):
        """What it probably costs, or None when a price is unknown."""
        amounts = self.span(specs)
        return amounts and amounts[0]

    def span(self, specs):
        """What it probably costs, and the most if no service but the last has an answer.

        A run stops at the first service that answers, so the first one is the likely price.
        """
        likely = highest = Decimal(0)
        if self.meter.test_mode:
            return likely, highest
        try:
            for spec in specs:
                always = Decimal(0)
                if spec.get("checker"):
                    checker = spec.get("checker_provider", spec["provider"])
                    always += self.model_cost(
                        checker, spec.get("checker_model", spec.get("model"))
                    ) * len(spec.get("answers", [None]))
                if spec["source"] == "contacts":
                    always += options_price(spec, self.meter)
                    steps = [
                        self.meter.price(FINDERS[provider]) * spec["limit"]
                        for provider in usable_finders(
                            spec["providers"], self.saved, False
                        )
                    ]
                else:
                    sources = spec.get("waterfall", [spec["source"]])
                    steps = [
                        self.step(spec, source)
                        for source in usable_sources(sources, self.saved, False)
                    ]
                likely += always + steps[0]
                highest += always + sum(steps)
        except (KeyError, ProviderError):
            return None
        return likely, highest

    def step(self, spec, source):
        if source == "web":
            if self.search_cost is None:
                raise ProviderError("Unknown search price")
            cost = self.model_cost(spec["provider"], spec.get("model"))
            # Backup readers count only once this workspace has used them.
            readers = sum(self.model_rates.get(r, 0) for r in READERS)
            return self.search_cost + cost + readers
        if source == "ai":
            return self.model_cost(spec["provider"], spec.get("model"))
        if source == "http":
            return Decimal(spec["cost"])
        if source in ("input", "calculated", "answer", "lookup"):
            return Decimal(0)
        return self.meter.price(source)


class RunPrices(ResearchPrices):
    """Use model-specific history or clearly signal a token-count assumption."""

    rough = False

    @cached_property
    def observed(self):
        return {
            (provider, model): cost
            for provider, model, cost in self.db.execute(
                select(
                    ResponseCache.provider,
                    ResponseCache.model,
                    func.avg(ResponseCache.cost),
                )
                .where(ResponseCache.model.is_not(None))
                .group_by(ResponseCache.provider, ResponseCache.model)
            )
        }

    def model_cost(self, provider, model):
        if (provider, model) in self.observed:
            return self.observed[provider, model]
        price = self.meter.price
        amount = (
            1000 * price(f"{provider}/{model}/input")
            + 250 * price(f"{provider}/{model}/output")
        ) / 1_000_000
        self.rough = True
        return amount

    def cell(self, spec):
        if spec.get("type") == "reasoning":
            if "prompt" not in spec:
                return Decimal(0), Decimal(0)
            spec = {**spec, "source": "ai"}
        return self.span([spec])


def row_price(missing, specs, prices, criterion):
    if "formula" not in criterion and not prices.meter.test_mode:
        return None
    return prices.estimate([specs[name] for name in missing])


def alternatives(target, count, details, spec, params, specs, prices):
    if not target or count >= target:
        return []
    result = []
    for info, events in crossings(spec, params, details):
        for direction, points in events.items():
            gains = []
            for edge in sorted(points, reverse=direction < 0):
                gains.extend(rid for rid, add in points[edge] if add)
                if count + len(gains) >= target:
                    result.append(
                        {
                            **info,
                            "kind": "threshold",
                            "value": edge,
                            "gained": len(gains),
                            "row_ids": gains,
                            "cost": "0",
                        }
                    )
                    break
    missing = [r for r in details if r["missing"]]
    if missing:
        costs = [row_price(r["missing"], specs, prices, spec) for r in missing]
        result.append(
            {
                "kind": "research",
                "rows": len(missing),
                "row_ids": [r["row_id"] for r in missing],
                "cost": None if None in costs else str(sum(costs)),
            }
        )
    result.append({"kind": "accept", "count": count, "cost": "0"})
    return result


def tipping_points(spec, params, details):
    """Closed range of representable settings with identical membership."""
    result = []
    for info, events in crossings(spec, params, details):
        point = {
            **info,
            "minimum": None,
            "maximum": None,
            "decrease": None,
            "increase": None,
        }
        for direction, key, bound in [
            (-1, "decrease", "minimum"),
            (1, "increase", "maximum"),
        ]:
            group = events[direction]
            if not group:
                continue
            edge = max(group) if direction < 0 else min(group)
            gains = sum(add for _, add in group[edge])
            point[bound] = (
                edge - direction
                if type(edge) is int
                else math.nextafter(edge, -math.inf * direction)
            )
            point[key] = {
                "first_change": edge,
                "gained": gains,
                "lost": len(group[edge]) - gains,
            }
        result.append(point)
    return result
