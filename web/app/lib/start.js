export const LINKS = {
  github: "https://github.com/ambrose-hq/OpenClay",
  // Placeholders until the profiles exist.
  x: "https://x.com",
  linkedin: "https://www.linkedin.com",
};

const NAME = "get-started";

/** What this browser remembers: links opened, the page hidden, the star asked for. */
export function remembered(store) {
  try {
    return JSON.parse(store().getItem(NAME)) || {};
  } catch {
    return {}; // Storage can be blocked. The page still works.
  }
}

export function remember(store, change) {
  const next = { ...remembered(store), ...change };
  try {
    store().setItem(NAME, JSON.stringify(next));
  } catch {}
  return next;
}

/** The cards in order. A member cannot add keys or invite, so does not see those. */
export function steps({ role, keys, tables, team }, opened) {
  const manages = role === "owner" || role === "local";
  return [
    manages && {
      id: "key",
      title: "Add your first key",
      text: "Connect an AI model or a search service. You pay them directly, at their price.",
      action: "Add a key",
      done: keys > 0,
    },
    {
      id: "github",
      title: "Star us on GitHub",
      text: "Open Prospect is open source. A star helps other people find it.",
      action: "Open GitHub",
      link: LINKS.github,
      done: !!opened.github,
    },
    {
      id: "list",
      title: "Start your first list",
      text: "Upload a CSV, bring a Clay export or paste some websites.",
      action: "Start a list",
      done: tables > 0,
    },
    role === "owner" && {
      id: "invite",
      title: "Invite a teammate",
      text: "Work on the same tables and share what you have already researched.",
      action: "Invite someone",
      done: team > 1,
    },
    {
      id: "x",
      title: "Follow us on X",
      text: "Short posts when something new is ready.",
      action: "Open X",
      link: LINKS.x,
      done: !!opened.x,
    },
    {
      id: "linkedin",
      title: "Follow us on LinkedIn",
      text: "Product news and how teams use it.",
      action: "Open LinkedIn",
      link: LINKS.linkedin,
      done: !!opened.linkedin,
    },
  ].filter(Boolean);
}

/** Ask for a star once, after a run that answered something. */
export const askForStar = (run, opened) =>
  run?.status === "completed" &&
  run.done > 0 &&
  !opened.github &&
  !opened.asked;
