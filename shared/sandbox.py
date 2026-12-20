"""The same inputs yield the same synthetic evidence without keys or network I/O."""

import json
from decimal import Decimal

from sqlalchemy import select

from shared.hashing import content_hash
from shared.models import Workspace
from shared.provider_runtime import Result, price
from shared.providers import Providers
from shared.workspaces import workspace_id


def enabled(db, *, lock=False):
    query = select(Workspace.test_mode).where(Workspace.id == workspace_id(db))
    if lock:
        query = query.with_for_update(read=True)
    return db.scalar(query)


class ProviderMode:
    def price(self, key):
        return Decimal(0) if self.test_mode else price(key)

    def providers(self, session):
        return Synthetic() if self.test_mode else Providers(session)


class Synthetic:
    @staticmethod
    def number(text):
        return int(content_hash(text)[:8], 16) % 10000 + 1

    def company(self, domain):
        n = self.number(domain)
        return Result(
            {
                "match": True,
                "employee_count": n,
                "industry": "Test industry",
                "location": "Test city",
                "total_funding_raised": n * 1000,
            }
        )

    def enrich(self, provider, domain):
        return self.company(provider + ":" + domain)

    def hunter_contacts(self, domain, role, limit):
        return Result({"contacts": [self.person(domain, role, "hunter")]})

    def people(self, domain, role, limit):
        return Result({"ids": [role]})

    def work_email(self, person_id, domain):
        return Result({"contact": self.person(domain, person_id, "apollo")})

    def person(self, domain, role, source):
        return {
            "name": "Test Contact",
            "email": f"test-{self.number(domain + role)}@example.invalid",
            "title": role,
            "source": source,
            "confidence": 100,
        }

    def search(self, query):
        return Result(
            {"results": [{"url": "https://example.invalid/" + content_hash(query)}]}
        )

    def fetch(self, url):
        return Result({"text": f"Synthetic test record {self.number(url)}"})

    def chat(self, provider, model, prompt):
        context = json.loads(prompt[prompt.index("{") :])
        n = self.number(prompt)
        answer = {"value": bool(n % 2)}
        if "pages" in context:
            page = context["pages"][0]
            value = {
                "number": n,
                "bool": bool(n % 2),
                "date": "2026-01-01",
                "string": f"Test {n}",
                "list": [n],
            }[context["type"]]
            answer = {"value": value, "source_url": page["url"], "quote": page["text"]}
        return Result({"json": answer})
