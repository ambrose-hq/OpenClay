import assert from "node:assert/strict";
import { mock, test } from "node:test";
import { ignoreSecondTap } from "../app/lib/taps.js";

const click = (clientX, clientY, detail = 1) =>
  Object.assign(new Event("click", { cancelable: true }), {
    clientX,
    clientY,
    detail,
  });

test("only a second tap on the same spot is ignored, and only for a moment", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const page = new EventTarget();
  ignoreSecondTap(click(100, 200), page);
  const pressed = mock.fn();
  page.addEventListener("click", pressed);
  const tap = (...at) => {
    const event = click(...at);
    page.dispatchEvent(event);
    return event.defaultPrevented;
  };
  assert.equal(tap(104, 195), true);
  // Someone quick who presses another button means it.
  assert.equal(tap(100, 260), false);
  assert.equal(pressed.mock.callCount(), 1);
  t.mock.timers.tick(500);
  assert.equal(tap(100, 200), false);
  assert.equal(pressed.mock.callCount(), 2);
});

test("a key press has no spot, so nothing after it is ignored", () => {
  const page = new EventTarget();
  ignoreSecondTap(click(0, 0, 0), page);
  const event = click(0, 0);
  page.dispatchEvent(event);
  assert.equal(event.defaultPrevented, false);
});
