/** A date in the reader's own way of writing it. */
export const day = (time) =>
  new Date(time).toLocaleDateString(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
  });

/** Where an invited company stands, in words. */
export const standing = ({ sent_at, joined_at }) =>
  joined_at ? "Joined " + day(joined_at) : "Invited " + day(sent_at);
