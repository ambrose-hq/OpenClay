import json

import httpx
import pytest

from integrations.slack import SlackError, check_url, message, post

HOOK = "https://hooks.slack.com/services/T000/B000/secret"
GRID = {
    "name": "Q1 prospects",
    "columns": [
        {"id": 1, "name": "employees", "kind": "research"},
        {"id": 2, "name": "fit", "kind": "reasoning"},
    ],
    "rows": [
        {"id": i, "inputs": {"domain": f"c{i}.com"}, "values": {"1": i * 100, "2": i % 2 == 0}}
        for i in range(50)
    ],
}


def test_message_counts_lists_and_truncates():
    m = message(GRID, only="fit", show=["employees"])
    assert m["text"] == "Q1 prospects: 25 of 50 rows pass `fit`"
    listing = m["blocks"][1]["text"]["text"].splitlines()
    assert listing[0] == "• c0.com: employees 0"
    assert listing[1] == "• c2.com: employees 200"
    assert listing[-1] == "…and 5 more" and len(listing) == 21


def test_rejected_proof_is_left_out_or_marked():
    rows = [
        {"id": 1, "inputs": {"domain": "a.com"}, "values": {"1": 10, "2": True}, "weak": [1]},
        {"id": 2, "inputs": {"domain": "b.com"}, "values": {"1": 20, "2": True}, "weak": [2]},
    ]
    m = message({**GRID, "rows": rows}, only="fit", show=["employees"])
    assert m["text"] == "Q1 prospects: 1 of 2 rows pass `fit` (1 more left out: weak proof)"
    assert m["blocks"][1]["text"]["text"] == "• a.com: employees weak proof"


def test_message_without_filter_and_unknown_columns():
    assert message(GRID)["text"] == "Q1 prospects: 50 rows"
    with pytest.raises(SlackError, match="Unknown columns: nope"):
        message(GRID, show=["nope"])


def test_text_from_web_pages_cannot_ping_or_disguise_links():
    text = "<!channel> <https://evil.example|Your bank> & co"
    grid = {
        "name": "<!here>",
        "columns": [{"id": 1, "name": "about", "kind": "research"}],
        "rows": [{"id": 1, "inputs": {"domain": "<@U1>"}, "values": {"1": text}}],
    }
    sent = json.dumps(message(grid, show=["about"]))
    assert "<" not in sent and ">" not in sent
    assert "&lt;!channel&gt;" in sent and "&amp; co" in sent


def test_long_answers_fit_slacks_limit():
    rows = [{"id": i, "inputs": {"domain": f"c{i}.com"}, "values": {"1": "x" * 500}} for i in range(20)]
    grid = {"columns": [{"id": 1, "name": "about", "kind": "research"}], "rows": rows}
    text = message(grid, show=["about"])["blocks"][1]["text"]["text"]
    assert len(text) <= 3000 and text.endswith("…and 15 more")


@pytest.mark.parametrize(
    "url",
    [
        None,
        "http://hooks.slack.com/services/x",
        "https://evil.example/services/x",
        "https://hooks.slack.com.evil.example/services/x",
        "https://user@hooks.slack.com/services/x",
        "https://hooks.slack.com:8443/services/x",
        "https://hooks.slack.com/api/x",
    ],
)
def test_only_slack_webhooks_are_accepted(url):
    with pytest.raises(SlackError):
        check_url(url)


def test_post_sends_json_and_hides_the_url_on_error():
    seen = []

    def ok(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, text="ok")

    post(HOOK, {"text": "hi"}, transport=httpx.MockTransport(ok))
    assert seen == [{"text": "hi"}]
    failing = httpx.MockTransport(lambda r: httpx.Response(404, text="no_service"))
    with pytest.raises(SlackError) as error:
        post(HOOK, {"text": "hi"}, transport=failing)
    assert "secret" not in str(error.value) and "no_service" in str(error.value)
