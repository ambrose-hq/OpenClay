"""What each service charges in USD, for whatever OPENCLAY_PRICES leaves out.

Read from the services' own price pages on 2026-12-28. Where the price depends on
the plan, this is the smallest paid plan, billed monthly, so that a budget is not
passed. Apollo's and Hunter's are from 2027-01-01.
"""

# USD per million tokens, in and out.
MODELS = {
    # developers.openai.com/api/docs/pricing
    "openai/gpt-6-luna": (0.10, 0.50),
    "openai/gpt-6.1-terra": (1, 5),
    "openai/gpt-6.2-sol": (2, 10),
    "openai/gpt-6.3-astra": (8, 40),
    # platform.claude.com/docs/en/about-claude/pricing
    "anthropic/claude-haiku-4-5": (1, 5),
    "anthropic/claude-haiku-5-5": (0.10, 0.50),
    "anthropic/claude-sonnet-5-5": (2, 10),
    "anthropic/claude-sonnet-5-6": (2, 10),
    "anthropic/claude-opus-5-5": (4, 20),
    "anthropic/claude-opus-5-6": (4, 20),
    # docs.adaptionlabs.ai/inference-stacks/models, in credits. The page gives no
    # price for a credit. One is taken as $1, which is what GLM-5.2's maker charges.
    "adaption/glm-5.2": (1.40, 4.40),
    "adaption/glm-5.3-flash": (0.15, 0.50),
    "adaption/deepseek-v4.1-flash-1017": (0.30, 1.20),
    "adaption/qwen3.5-397b": (0.55, 3.50),
    "adaption/gemma-4-31b-it": (0.09, 0.34),
}

DEFAULTS = {
    f"{model}/{side}": rate
    for model, rates in MODELS.items()
    for side, rate in zip(("input", "output"), rates, strict=True)
} | {
    "serper": 0.001,  # serper.dev: $50 for 50,000 searches
    "youcom": 0.005,  # you.com/pricing: $5 for 1,000 searches
    "youcom.page": 0.001,  # you.com/docs/administration/billing: $1 for 1,000 pages
    "firecrawl.page": 0.0017,  # firecrawl.dev/pricing: $5 for 3,000 extra credits
    "zenrows.page": 0.0022,  # zenrows.com/pricing: 5 of 45,000 credits for $19
    "pdl": 0.10,  # peopledatalabs.com/pricing/company: $100 for 1,000 records
    # hunter.io/pricing: $49 for 2,000 credits. One for each email, 0.2 for a company.
    "hunter": 0.0049,
    "hunter.contacts": 0.0245,
    # apollo.io/pricing: $65 for 2,500 credits. docs.apollo.io/docs/api-pricing: one for
    # each company, page of companies, or person without a phone number.
    "apollo": 0.026,
    "apollo.search": 0.026,
    "apollo.contact": 0.026,
    "reoon": 0.0012,  # reoon.com/email-verifier: $11.90 for 10,000 checks
    "fullenrich.mobile": 0.58,  # fullenrich.com/pricing: 10 of 500 credits for $29
}
