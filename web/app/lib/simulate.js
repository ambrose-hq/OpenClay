const number = (v) =>
  v.toLocaleString("en-US", { maximumFractionDigits: 4, useGrouping: "min2" });
const accounts = (n) => n + (n === 1 ? " account" : " accounts");

export const thresholdName = (t) => t.parameter || t.fact + " limit";

/** The scenario's criterion with one threshold moved to a suggested value. */
export function withThreshold({ column, spec, params }, option) {
  const criterion = { name: column, formula: spec.formula, params };
  if (option.parameter)
    return {
      ...criterion,
      params: { ...params, [option.parameter]: option.value },
    };
  // The API marks a number written into the formula with a placeholder name.
  return {
    ...criterion,
    formula: option.formula.replace(option.variable, () => option.value),
  };
}

export function optionText(option, target) {
  if (option.kind === "threshold")
    return `Change ${thresholdName(option)} from ${number(option.current)} to ${number(option.value)}: adds ${accounts(option.gained)}`;
  if (option.kind === "research")
    return `Research ${accounts(option.rows)} with missing facts`;
  return `Accept ${accounts(option.count)}, ${target - option.count} short of your target`;
}

export const unansweredText = (n) =>
  `${accounts(n)} can’t qualify, because a column this rule reads was skipped or found nothing for ${n === 1 ? "it" : "them"}.`;

export function tippingText(t) {
  const { minimum: low, maximum: high } = t;
  const range =
    low == null && high == null
      ? "can take any value"
      : low == null
        ? `can go up to ${number(high)}`
        : high == null
          ? `can go down to ${number(low)}`
          : low === high
            ? `has no room to move from ${number(low)}`
            : `can move between ${number(low)} and ${number(high)}`;
  const edges = [t.decrease, t.increase].filter(Boolean).map((edge) => {
    const effects = [
      edge.gained && accounts(edge.gained) + (edge.gained === 1 ? " joins" : " join"),
      edge.lost && accounts(edge.lost) + (edge.lost === 1 ? " drops out" : " drop out"),
    ].filter(Boolean);
    return ` At ${number(edge.first_change)}, ${effects.join(" and ")}.`;
  });
  return `${range}${low === high && low != null ? "" : " without changing the list"}.${edges.join("")}`;
}
