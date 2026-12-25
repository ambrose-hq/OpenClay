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
  "Emails and phone numbers": { reoon: "Reoon", fullenrich: "FullEnrich" },
};
const NAMES = Object.assign({}, ...Object.values(PROVIDERS));

/** A saved key can be for a service that is not offered above, so keep its id. */
export const providerName = (id) => NAMES[id] ?? id;
