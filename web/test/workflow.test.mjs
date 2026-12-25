import assert from "node:assert/strict";
import test from "node:test";
import { layout, onlyWhen, starts } from "../app/lib/workflow.js";

const column = (id, name, reads = [], run_if = null) => ({
  id,
  name,
  reads,
  run_if,
});
const names = ({ levels }) =>
  levels.map((l) => l.filter((s) => !s.gap).map((s) => s.column.name));

test("each column stands after everything it waits for", () => {
  const drawn = layout([
    column(1, "summary", ["fit", "staff", "domain"]),
    column(2, "staff", ["domain"]),
    column(3, "news", ["domain"], '{{ fit }} == true and {{city}} != ""'),
    column(4, "fit", ["staff"], "{{staff}} > 10"),
  ]);
  assert.deepEqual(
    names(drawn).map((level) => level.sort()),
    [["staff"], ["fit"], ["news", "summary"]],
  );
  const { levels, links } = drawn;
  const [news, summary] = [3, 1].map((id) =>
    levels[2].find((s) => s.id === id),
  );
  assert.deepEqual(summary.fields, ["domain"]);
  assert.deepEqual(
    summary.after.map((a) => a.id),
    [4, 2],
  );
  assert.deepEqual(news.after, [{ id: 4, name: "fit", condition: true }]);
  // A column that is used and checked gets one line, for its use.
  const fit = levels[1].find((s) => s.id === 4);
  assert.deepEqual(fit.after, [{ id: 2, name: "staff" }]);
  // The link from staff to summary skips a level, and gets a gap there.
  const skips = links.filter((l) => l.through.length);
  assert.deepEqual([skips.length, skips[0].from, skips[0].to], [1, 2, 1]);
  assert.ok(levels[1].some((s) => s.gap && s.id === skips[0].through[0]));
  assert.equal(links.filter((l) => l.from === "rows").length, 1);
});

test("steps stand next to what they come after", () => {
  const levels = layout([
    column(1, "a"),
    column(2, "b"),
    column(3, "from_b", ["b"]),
    column(4, "from_a", ["a"]),
  ]);
  assert.deepEqual(names(levels)[1], ["from_a", "from_b"]);
});

test("a circle still gives a drawing", () => {
  const levels = layout([column(1, "a", ["b"]), column(2, "b", ["a"])]);
  assert.deepEqual(names(levels), [["a", "b"]]);
  assert.deepEqual(layout([]), { levels: [], links: [] });
});

test("conditions and starts read as sentences", () => {
  assert.equal(onlyWhen(null), undefined);
  assert.equal(onlyWhen("{{good_fit}} == true"), "Good fit is yes");
  assert.equal(onlyWhen("{{staff}} > 200"), "Staff is above 200");
  assert.equal(
    onlyWhen("LEN({{ city }}) > 3 or {{staff}} > 1"),
    "LEN(city) > 3 or staff > 1",
  );
  const columns = [column(1, "good_fit"), column(2, "staff")];
  assert.deepEqual(starts(null, null, columns), []);
  assert.deepEqual(starts({ enabled: false }, null, columns), []);
  assert.deepEqual(
    starts(
      { column_ids: [] },
      { frequency: "weekly", column_ids: [1] },
      columns,
    ),
    ["New rows start it.", "Checked again every week for Good fit."],
  );
});
