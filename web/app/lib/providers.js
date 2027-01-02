/** The services a key can be saved for, by what they do. */
export const PROVIDERS = {
  "AI model": {
    openai: "OpenAI",
    anthropic: "Anthropic",
    adaption: "Adaption",
  },
  "Web search": { serper: "Serper", youcom: "You.com" },
  "Reading web pages": { firecrawl: "Firecrawl", zenrows: "ZenRows" },
  "Company data": { pdl: "People Data Labs" },
  "People, emails and phone numbers": {
    hunter: "Hunter",
    apollo: "Apollo",
    reoon: "Reoon",
    fullenrich: "FullEnrich",
  },
};
const NAMES = Object.assign({}, ...Object.values(PROVIDERS));

/** A saved key can be for a service that is not offered above, so keep its id. */
export const providerName = (id) => NAMES[id] ?? id;

const ANSWERS = "Reads what was found on the web and writes your answers.";
const BLOCKED = "Opens web pages that Open Prospect cannot read by itself.";
const TWICE =
  "If you have to sign in there first, open this link again afterwards.";
/** What each service does here, and the page of the service where its key is made. */
export const KEY_HELP = {
  openai: {
    does: ANSWERS,
    note: "OpenAI bills this separately, even if you already pay for ChatGPT.",
    link: "https://platform.openai.com/api-keys",
  },
  anthropic: {
    does: ANSWERS,
    note: "Anthropic bills this separately, even if you already pay for Claude.",
    link: "https://platform.claude.com/keys/api-keys",
  },
  adaption: {
    does: ANSWERS,
    note: TWICE,
    link: "https://adaptionlabs.ai/app/settings?tab=api_keys",
  },
  serper: {
    does: "Searches Google for pages about each company.",
    note: TWICE,
    link: "https://serper.dev/api-keys",
  },
  youcom: {
    does: "Searches the web for pages about each company, and opens pages that Open Prospect cannot read by itself.",
    link: "https://you.com/platform/api-keys",
  },
  firecrawl: {
    does: BLOCKED,
    link: "https://www.firecrawl.dev/app/api-keys",
  },
  zenrows: {
    does: BLOCKED,
    note: TWICE,
    link: "https://app.zenrows.com/settings/api-keys",
  },
  pdl: {
    does: "Gives facts about a company, such as its size and industry.",
    link: "https://dashboard.peopledatalabs.com/api-keys",
  },
  hunter: {
    does: "Finds people at a company with their work emails, and gives facts such as the company’s size and industry.",
    note: TWICE,
    link: "https://hunter.io/api-keys",
  },
  apollo: {
    does: "Finds people at a company with their work emails, and gives facts such as the company’s size and funding.",
    note: "When you make the key, let it use mixed_people/api_search, people/match and organizations/enrich.",
    link: "https://developer.apollo.io/keys",
  },
  reoon: {
    does: "Checks whether an email address works.",
    note: TWICE,
    link: "https://emailverifier.reoon.com/api-settings/",
  },
  fullenrich: {
    does: "Finds mobile numbers for the people that Hunter or Apollo finds.",
    link: "https://app.fullenrich.com/app/api",
  },
};
