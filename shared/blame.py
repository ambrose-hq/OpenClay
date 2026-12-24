"""Replay deterministic recipes over immutable results and reduce the change set."""

from dataclasses import dataclass
from functools import lru_cache
from types import SimpleNamespace

from sqlalchemy import select

from shared.formulas import formula_value
from shared.models import CellRun, RecipeVersion
from shared.runs import SegmentConflict, row_stage


def minimize(changes, reproduces):
    """Delta debugging, followed by an explicit one-at-a-time confirmation."""
    current = list(changes)
    if not reproduces(current):
        raise ValueError("Full replay did not reproduce the saved result")
    if reproduces([]):
        return []
    parts = 2
    while len(current) > 1:
        width = (len(current) + parts - 1) // parts
        for i in range(0, len(current), width):
            complement = current[:i] + current[i + width :]
            if reproduces(complement):
                current = complement
                parts = max(2, parts - 1)
                break
        else:
            if parts >= len(current):
                break
            parts = min(2 * parts, len(current))
    if not reproduces(current) or any(
        reproduces(current[:i] + current[i + 1 :]) for i in range(len(current))
    ):
        raise ValueError("Could not confirm an irreducible explanation")
    return current


@dataclass
class Rule:
    spec: dict
    params: dict
    deps: dict
    segment: str | None


class Frame:
    def __init__(self, db, run, target):
        if run.status != "completed" or "snapshot" not in run.scope:
            raise ValueError("Choose two completed runs with result snapshots")
        snapshot = run.scope["snapshot"]
        self.rows = snapshot["rows"]
        self.stages = {s["id"]: s for s in run.scope["stages"]}
        self.columns = set()

        def visit(cid):
            if cid not in self.columns:
                self.columns.add(cid)
                for parent in self.stages[cid]["all_deps"]:
                    visit(parent)

        if target not in self.stages:
            raise ValueError("Choose a column included in both runs")
        visit(target)
        if len(self.rows) * len(self.columns) > 500000:
            raise ValueError("Choose a smaller cohort for replay")
        versions = {
            h
            for c in self.columns
            for h in [self.stages[c]["version"], *self.stages[c]["segment_deps"]]
        }
        self.specs = dict(
            db.execute(
                select(RecipeVersion.content_hash, RecipeVersion.spec).where(
                    RecipeVersion.content_hash.in_(versions)
                )
            ).all()
        )
        ids = [rid for c in self.columns for rid in snapshot["cells"][str(c)].values()]
        self.values = {}
        self.reasons = {}
        for start in range(0, len(ids), 5000):
            for row, col, value, reason in db.execute(
                select(
                    CellRun.row_id, CellRun.column_id, CellRun.value, CellRun.change
                ).where(
                    CellRun.table_id == run.table_id,
                    CellRun.id.in_(ids[start : start + 5000]),
                )
            ):
                self.values[str(row), col] = value
                self.reasons[str(row), col] = reason or {}

        if len(self.values) != len(ids):
            raise ValueError("Some results in this snapshot were deleted")

    def rule(self, row, cid):
        if cid not in self.columns:
            return Rule({}, {}, {}, None)
        try:
            stage = row_stage(
                self.stages[cid], SimpleNamespace(segment_tags=self.rows[row][1])
            )
        except SegmentConflict:
            return Rule({"conflict": True}, {}, {}, "conflict")
        return Rule(
            self.specs[stage["version"]],
            stage["params"],
            stage["deps"],
            stage.get("segment"),
        )


def changed_fields(a, b):
    return sorted(
        k
        for k in a.keys() | b.keys()
        if k not in a or k not in b or a[k] != b[k] or type(a[k]) is not type(b[k])
    )


def compare(db, before, after, target, metric):
    if before.scope.get("test_mode") != after.scope.get("test_mode"):
        raise ValueError("Choose runs in the same provider mode")
    old, new = Frame(db, before, target), Frame(db, after, target)
    rows = sorted(
        (
            r
            for r in old.rows.keys() & new.rows.keys()
            if old.rows[r][0] == new.rows[r][0]
        ),
        key=int,
    )
    if not rows:
        raise ValueError("No shared rows with unchanged inputs")
    columns = sorted(old.columns | new.columns)
    if len(rows) * len(columns) > 500000:
        raise ValueError("Choose a smaller cohort for replay")
    candidates = {}
    plans = {}
    for row in rows:
        for cid in columns:
            left, right = old.rule(row, cid), new.rule(row, cid)
            name = (new.stages.get(cid) or old.stages[cid]).get("name", str(cid))
            group = (cid, left.segment, right.segment)
            base = {
                "before_segment": left.segment,
                "after_segment": right.segment,
                "column_id": cid,
                "column": name,
                "segment": right.segment or left.segment,
            }
            pinned = any(
                frame.reasons.get((row, cid), {}).get("kind") == "user_correction"
                for frame in (old, new)
            )
            if not pinned and "formula" in left.spec and "formula" in right.spec:
                version = (*group, "formula")
                if left.spec["formula"] != right.spec["formula"]:
                    candidates[version] = {
                        **base,
                        "kind": "formula",
                        "field": "formula",
                        "before": left.spec["formula"],
                        "after": right.spec["formula"],
                    }
                params = changed_fields(left.params, right.params)
                for key in params:
                    field = "params." + key
                    candidates[(*group, field)] = {
                        **base,
                        "kind": "parameter",
                        "field": field,
                        "before": left.params.get(key),
                        "after": right.params.get(key),
                    }
                plans[row, cid] = (left, right, group, params)
            else:
                # No fresh network calls. Treat each opaque output change as one observation.
                prior = old.values.get((row, cid))
                current = new.values.get((row, cid))
                if type(prior) is not type(current) or prior != current:
                    fields = changed_fields(left.spec, right.spec) + [
                        "params." + k for k in changed_fields(left.params, right.params)
                    ]
                    candidates[(*group, "observations")] = {
                        **base,
                        "kind": "observed",
                        "field": "observations",
                        "fields": fields,
                    }
                plans[row, cid] = (None, None, group, [])

    def score(value):
        if metric == "filled":
            return value is not None
        if value is not None and type(value) is not bool:
            raise ValueError("Use filled for non-boolean columns")
        return value is True

    def recorded(frame):
        return tuple(score(frame.values.get((row, target))) for row in rows)

    baseline = recorded(old)
    expected = recorded(new)
    attempts = 0

    def replay(selection):
        nonlocal attempts
        attempts += 1
        if attempts * len(rows) * len(columns) > 10000000:
            raise ValueError("Too many combinations to confirm. Compare fewer changes")
        selected = set(selection)

        @lru_cache(maxsize=4096)
        def value(row, cid):
            left, right, group, params = plans[row, cid]
            if left is None:
                frame = new if (*group, "observations") in selected else old
                return frame.values.get((row, cid))
            rule = right if (*group, "formula") in selected else left
            facts = {name: value(row, dep) for name, dep in rule.deps.items()}
            if any(v is None for v in facts.values()):
                return None
            settings = left.params.copy()
            for key in params:
                if (*group, "params." + key) in selected:
                    if key in right.params:
                        settings[key] = right.params[key]
                    else:
                        settings.pop(key, None)
            return formula_value(rule.spec["formula"], {**settings, **facts})

        return tuple(score(value(row, target)) for row in rows)

    def matches(selection):
        try:
            return replay(selection) == expected
        except (KeyError, TypeError, RecursionError):
            # Some intermediate combinations are invalid, e.g. a missing new parameter.
            return False

    try:
        if replay([]) != baseline:
            raise ValueError("Baseline replay did not match the saved results")
    except (KeyError, TypeError, RecursionError):
        raise ValueError(
            "Cannot reconstruct baseline from stored observations"
        ) from None
    minimal = minimize(list(candidates), matches)
    changed = [
        int(r) for r, a, b in zip(rows, baseline, expected, strict=True) if a != b
    ]
    reasons = []
    total = 0
    for row in rows:
        for cid in columns:
            reason = new.reasons.get((row, cid))
            if (
                reason
                and reason.get("kind") != "initial"
                and reason != old.reasons.get((row, cid))
            ):
                total += 1
                if len(reasons) < 500:
                    reasons.append({"row_id": int(row), "column_id": cid, **reason})
    return {
        "reasons": reasons,
        "reasons_total": total,
        "metric": metric,
        "before": sum(baseline),
        "after": sum(expected),
        "delta": sum(expected) - sum(baseline),
        "rows_compared": len(rows),
        "excluded_rows": len(old.rows.keys() | new.rows.keys()) - len(rows),
        "changed_rows": len(changed),
        "sample_row_ids": changed[:20],
        "changes": [candidates[key] for key in minimal],
        "confirmed": True,
        "replays": attempts,
    }
