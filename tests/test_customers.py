from datetime import timedelta

import pytest
from sqlalchemy import select
from test_signin import CONFIRM, COOKIE, MAGIC, browser, mails  # noqa: F401
from test_workspaces import account

from shared.models import CustomerInvite, User, Workspace

PATH = "/v1/customers"
ACME = {"company": " Acme ", "email": "Ann@acme.example"}


@pytest.fixture
def admin(browser, db, monkeypatch):  # noqa: F811
    monkeypatch.delenv("OPENCLAY_SIGNUP_EMAILS")
    monkeypatch.setenv("OPENCLAY_ADMIN_EMAILS", "Boss@example.org, other@example.org")
    return account(db, "boss", "member")[1]


def later(db, email):
    """Put the last email more than a minute back."""
    from shared.models import SignInLink

    db.get(CustomerInvite, email).sent_at -= timedelta(minutes=2)
    for link in db.scalars(select(SignInLink).filter_by(email=email)):
        link.sent_at -= timedelta(minutes=2)
    db.commit()


def token(mails):  # noqa: F811
    return {"token": mails[-1][1].split("#token=")[1]}


def test_only_admins_with_a_session(browser, db, mails, admin, monkeypatch):  # noqa: F811
    _, owner = account(db, "owner")
    key = browser.post("/v1/access-keys", json={"name": "k"}, headers=owner).json()
    monkeypatch.setenv("OPENCLAY_ADMIN_EMAILS", "boss@example.org *")
    for who in (owner, {"Authorization": "Bearer " + key["token"]}, {}):
        for call in (
            browser.get(PATH, headers=who),
            browser.post(PATH, json=ACME, headers=who),
            browser.post(PATH + "/cancel", json=ACME, headers=who),
        ):
            assert call.status_code == (403 if who else 401)
    assert mails == [] and not db.scalar(select(CustomerInvite))
    assert browser.get("/v1/me", headers=owner).json()["admin"] is False
    assert browser.get("/v1/me", headers=admin).json()["admin"] is True
    monkeypatch.delenv("OPENCLAY_ADMIN_EMAILS")
    assert browser.get(PATH, headers=admin).status_code == 403


def test_admin_access_key_and_company_session_are_refused(browser, db, monkeypatch):  # noqa: F811
    from shared.auth import issue_token

    monkeypatch.setenv("OPENCLAY_ADMIN_EMAILS", "chief@example.org")
    wid, _ = account(db, "chief")
    uid = db.scalar(select(User.id).filter_by(email="chief@example.org"))
    for extra in ({"kind": "access"}, {"kind": "session", "company": True}):
        bearer = issue_token(db, wid, uid, **extra)
        db.commit()
        who = {"Authorization": "Bearer " + bearer}
        assert browser.get(PATH, headers=who).status_code == 403


def test_company_starts_its_own_named_workspace(browser, db, mails, admin):  # noqa: F811
    assert browser.post(PATH, json=ACME, headers=admin).status_code == 202
    [row] = browser.get(PATH, headers=admin).json()
    assert row["company"] == "Acme" and row["email"] == "ann@acme.example"
    assert row["joined_at"] is None
    info = browser.post(CONFIRM, json=token(mails)).json()
    assert info["role"] == "owner" and info["admin"] is False
    assert [w["name"] for w in browser.get("/v1/workspaces").json()] == ["Acme"]
    assert browser.get(PATH, headers=admin).json()[0]["joined_at"]
    # A used invitation can't be cancelled or sent again.
    assert browser.post(PATH, json=ACME, headers=admin).status_code == 409
    assert browser.post(PATH + "/cancel", json=ACME, headers=admin).status_code == 404
    # The next sign-in opens the same workspace.
    later(db, "ann@acme.example")
    browser.cookies.delete(COOKIE)
    browser.post(MAGIC, json={"email": "ann@acme.example"})
    again = browser.post(CONFIRM, json=token(mails)).json()
    assert again["workspace_id"] == info["workspace_id"]


def test_expired_email_still_lets_them_sign_in(browser, db, mails, admin):  # noqa: F811
    browser.post(PATH, json=ACME, headers=admin)
    later(db, "ann@acme.example")
    old = token(mails)
    browser.post(MAGIC, json={"email": "ann@acme.example"})
    assert len(mails) == 2 and browser.post(CONFIRM, json=old).status_code == 400
    browser.post(CONFIRM, json=token(mails))
    assert browser.get("/v1/workspaces").json()[0]["name"] == "Acme"


def test_cancel_ends_the_link_and_the_place(browser, db, mails, admin):  # noqa: F811
    browser.post(PATH, json=ACME, headers=admin)
    assert browser.post(PATH + "/cancel", json=ACME, headers=admin).status_code == 204
    assert browser.get(PATH, headers=admin).json() == []
    assert browser.post(CONFIRM, json=token(mails)).status_code == 403
    browser.post(MAGIC, json={"email": "ann@acme.example"})
    assert len(mails) == 1
    assert not db.scalar(select(User).filter_by(email="ann@acme.example"))


def test_inviting_right_after_cancelling_sends_a_new_email(browser, mails, admin):  # noqa: F811
    browser.post(PATH, json=ACME, headers=admin)
    browser.post(PATH + "/cancel", json=ACME, headers=admin)
    assert browser.post(PATH, json=ACME, headers=admin).status_code == 202
    assert len(mails) == 2 and len(browser.get(PATH, headers=admin).json()) == 1
    assert browser.post(CONFIRM, json=token(mails)).json()["role"] == "owner"


def test_send_again(browser, db, mails, admin):  # noqa: F811
    browser.post(PATH, json=ACME, headers=admin)
    assert browser.post(PATH, json=ACME, headers=admin).status_code == 429
    later(db, "ann@acme.example")
    renamed = {**ACME, "company": "Acme Inc"}
    assert browser.post(PATH, json=renamed, headers=admin).status_code == 202
    assert len(mails) == 2
    assert [c["company"] for c in browser.get(PATH, headers=admin).json()] == [
        "Acme Inc"
    ]


def test_someone_with_a_workspace_gets_another(browser, db, mails, admin):  # noqa: F811
    first, _ = account(db, "guest", "member")
    browser.post(PATH, json={**ACME, "email": "guest@example.org"}, headers=admin)
    info = browser.post(CONFIRM, json=token(mails)).json()
    assert info["workspace_id"] != first and info["role"] == "owner"
    assert len(browser.get("/v1/workspaces").json()) == 2


def test_nothing_is_saved_when_the_email_fails(browser, db, admin, monkeypatch):  # noqa: F811
    monkeypatch.delenv("OPENCLAY_SMTP_HOST")
    assert browser.post(PATH, json=ACME, headers=admin).status_code == 503
    db.rollback()
    assert not db.scalar(select(CustomerInvite))


def test_the_email_names_the_company(browser, admin, monkeypatch):  # noqa: F811
    sent = []

    class Smtp:
        def __init__(self, *_, **__):
            pass

        __enter__ = lambda self: self  # noqa: E731
        __exit__ = login = lambda *_: None  # noqa: E731

        def send_message(self, message):
            sent.append(message)

    monkeypatch.setattr("api.signin.smtplib.SMTP_SSL", Smtp)
    monkeypatch.setenv("OPENCLAY_SMTP_PORT", "465")
    assert browser.post(PATH, json=ACME, headers=admin).status_code == 202
    [message] = sent
    assert message["Subject"] == "Your invitation to Open Prospect"
    text = message.get_content()
    assert "workspace for Acme." in text and "48 hours" in text
    assert "https://app.example.org/sign-in" in text


@pytest.mark.parametrize("company", ["", "  ", "a\nb", "x" * 121])
def test_bad_company_names(browser, db, admin, company):  # noqa: F811
    body = {**ACME, "company": company}
    assert browser.post(PATH, json=body, headers=admin).status_code == 422
    assert not db.scalar(select(Workspace).filter_by(name=company))
