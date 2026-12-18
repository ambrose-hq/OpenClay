"use client";

const paths = {
  grid: "M3 4h18v16H3z M3 10h18 M10 4v16",
  simulate: "M9 3h6 M10 3v6l-6 10q-1 2 2 2h12q3 0 2-2L14 9V3 M8 14h8",
  plus: "M5 12h14M12 5v14",
  upload: "M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5",
  download: "M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4",
  key: "M14 14a6 6 0 1 0-4-4l-7 7v4h4v-3h3l4-4ZM16 8h.1",
  sun: "M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5",
  moon: "M20.5 14A9 9 0 0 1 10 3.5 9 9 0 1 0 20.5 14Z",
  start: "M6 4l13 8-13 8Z",
  search: "M16 10a6 6 0 1 1-12 0 6 6 0 0 1 12 0Zm-2 4 6 6",
  formula: "M19 5h-3q-3 0-4 5l-1 5q-1 5-4 5H5M7 11h10",
  tag: "M3 4h8l10 10-7 7L3 11ZM8 8h.1",
  text: "M5 8V5h14v3m-7-3v14M9 19h6",
  close: "M6 6l12 12M6 18 18 6",
};
export function Icon({ name }) {
  return (
    <svg
      aria-hidden="true"
      width="16"
      height="16"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={paths[name]} />
    </svg>
  );
}

export function Brand() {
  return (
    <h1 className="brand">
      <svg
        width="28"
        height="28"
        viewBox="0 0 28 28"
        fill="currentColor"
        aria-hidden="true"
      >
        <path d="M14 1 27 8 14 15 1 8Z M1 14l4-2 9 5 9-5 4 2-13 7Z M1 20l4-2 9 5 9-5 4 2-13 7Z" />
      </svg>
      OpenClay
    </h1>
  );
}

export function ThemeSwitch() {
  function toggle() {
    const root = document.documentElement;
    const mode = root.dataset.mode === "light" ? "dark" : "light";
    root.dataset.mode = mode;
    try {
      localStorage.setItem("openclay.mode", mode);
    } catch {
      // The switch still works when browser storage is disabled.
    }
  }
  return (
    <button type="button" className="theme" onClick={toggle}>
      <span className="to-light" title="Switch to light mode">
        <Icon name="sun" />
        <span className="sr">Switch to light mode</span>
      </span>
      <span className="to-dark" title="Switch to dark mode">
        <Icon name="moon" />
        <span className="sr">Switch to dark mode</span>
      </span>
    </button>
  );
}
