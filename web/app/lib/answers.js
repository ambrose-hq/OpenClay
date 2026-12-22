/** A person's typed answer, in the column's type. Throws a message to show them. */
export function parseAnswer(type, text) {
  const value = text.trim();
  if (!value) throw new Error("Enter the right answer");
  if (type === "bool") return value === "true";
  if (type === "number") {
    const n = Number(value.replaceAll(",", ""));
    if (!Number.isFinite(n)) throw new Error("Enter a number");
    return n;
  }
  if (type === "list")
    return value
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean);
  return value;
}

/** Why this answer replaced the one before it. */
export function changeText(change, kind) {
  switch (change?.kind) {
    case "user_correction":
      return "Corrected by a person";
    case "correction_removed":
      return "Correction removed, original answer restored";
    case "source_changed": {
      const what =
        kind === "reasoning" ? "A fact behind it changed" : "The source changed";
      return change.scheduled ? what + ", found by a scheduled refresh" : what;
    }
    case "scheduled_refresh":
      return "Checked again on schedule";
    case "criteria_change":
      return "The question or rule changed";
    default:
      return "First answer";
  }
}
