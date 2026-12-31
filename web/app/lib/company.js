/** The part of an email address that says which company it belongs to. */
export const domainOf = (email) => email.trim().split("@").pop().toLowerCase();

const PROBLEMS = {
  "invite-only":
    "Open Prospect is invite-only. Ask your contact for an invitation.",
  "no-google": "Google sign-in is not set up here. Use an email link instead.",
  "company-only":
    "Your workspace needs your company login. Enter your work email and choose “Use your company login”.",
  "no-company":
    "This company has no company login here. Use an email link instead.",
  "company-expired":
    "That sign-in took too long or was interrupted. Try again.",
  "company-refused":
    "Your company’s login did not accept the sign-in. Try again, or ask the workspace owner to check its settings.",
  "company-start":
    "Enter your work email and choose “Use your company login”.",
  "company-busy":
    "Many people are signing in right now. Try again in a minute.",
  "company-owner":
    "You own this workspace, and your company’s login does not say that it checked your email. Sign in with an email link first, then use the company login once in the same browser.",
  "company-email":
    "Your company’s login did not share a work email that belongs to the company. Ask whoever manages it to check your account.",
  "company-changed":
    "This email belongs to an earlier account in the workspace. Ask the workspace owner to remove that member, then try again.",
};

/** Say what went wrong, from the code that the server puts in the address. */
export const problem = (hash) =>
  Object.hasOwn(PROBLEMS, hash.slice(1)) ? PROBLEMS[hash.slice(1)] : "";

/** Which step of the setup comes next. */
export function step(login) {
  if (!login) return "provider";
  if (!login.verified) return "domain";
  return login.worked_at ? "done" : "try";
}
