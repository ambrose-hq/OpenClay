/**
 * After this click the page moves under the finger, so the second tap of a double
 * tap would press whatever is there now. Ignore it on that spot for a moment.
 */
export function ignoreSecondTap({ clientX, clientY, detail }, page = window) {
  if (!detail) return; // Pressed with a key, which stays on its own button.
  function ignore(event) {
    const moved = Math.hypot(event.clientX - clientX, event.clientY - clientY);
    if (moved > 30) return;
    event.preventDefault();
    event.stopImmediatePropagation();
  }
  page.addEventListener("click", ignore, { capture: true });
  setTimeout(
    () => page.removeEventListener("click", ignore, { capture: true }),
    500,
  );
}
