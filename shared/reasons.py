"""Why an answer failed, as a short code that is safe to save and to show.

A code names a cause and a service, such as "no_key:openai". It never holds text from
a service, a key or an address. The web app puts it in words.

no_key       No key is saved. "search" stands for every web search service.
key_refused  The service did not accept the key.
refused      It refused the request, and its reply does not say more.
no_credit    No credit is left, or a spending limit is reached.
too_many     Too many requests.
limit        No credit left or too many requests. Its reply does not say which.
no_price     The server has no price for it in OPENCLAY_PRICES.
no_answer    It did not answer, or not with something usable.
page         Pages were found, but none could be read. Such a cell counts as unsupported.
other        Anything else.
"""

OTHER = "other"

# These do not document what their errors mean.
UNDOCUMENTED = {"serper", "reoon"}
# What the services call it in a reply when money, not speed, is the problem.
SPENT = {
    "openai": (
        "insufficient_quota",
        "credit_balance_exhausted",
        "billing_not_active",
        "spend_limit_exceeded",
        "organization_usage_limit_exceeded",
    ),
    "anthropic": (
        "enforced_spend_limit_reached",
        "credit balance is too low",
        "You have reached your specified",
    ),
    "youcom": ("spend_cap_exceeded",),
    "hunter": ("too_many_requests",),  # Its name for a used up allowance.
}


def cause(provider, response):
    status = response.status_code if response is not None else 0
    # Never by the charset that the reply names: a made-up one can raise or hang.
    body = response.content[:10_000] if 400 <= status < 500 else b""
    text = body.decode("utf-8", "replace")

    def says(*words):
        return any(word in text for word in words)

    if provider in UNDOCUMENTED:
        if status == 429:
            return "limit"
        return "refused" if 400 <= status < 500 else "no_answer"
    if status == 402 or (status in (400, 429) and says(*SPENT.get(provider, ()))):
        return "no_credit"
    if status == 401 or (provider == "apollo" and says("API_KEY_REQUIRED")):
        return "key_refused"
    if provider == "hunter" and status in (403, 429):
        # Hunter answers 403 when it is asked too often, and 429 for other blocks.
        named = says("free_credit_restricted", "_access")
        return "too_many" if status == 403 and not named else "refused"
    if status == 403:
        return "refused"
    if status == 429:
        if provider == "openai" and not says("rate_limit_exceeded", "slow_down"):
            return "limit"
        return "too_many"
    return "no_answer"


def refusal(provider, response):
    """The code for a reply that holds no answer, from what each service documents.

    Only fixed words are looked for in the reply. None of it is kept.
    """
    return f"{cause(provider, response)}:{provider}"


def count(state, reason):
    """Add one failed answer to a run's checkpoint."""
    failures = state.get("failures", {})
    state["failures"] = {**failures, reason: failures.get(reason, 0) + 1}
