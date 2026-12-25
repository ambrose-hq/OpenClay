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

    def http(self, url, kind):
        n = self.number(url)
        return {
            "number": n,
            "bool": bool(n % 2),
            "date": "2026-01-01",
            "string": f"Test {n}",
            "list": [n],
        }[kind]

    def hunter_contacts(self, domain, role, limit):
        return Result({"contacts": [self.person(domain, role, "hunter")]})

    def check_email(self, email):
        statuses = ("valid", "invalid", "risky", "unknown")
        return Result({"status": statuses[self.number(email) % 4], "detail": "test"})

    def start_mobiles(self, names, domain):
        found = {
            key: f"+1 202-555-01{self.number(domain + name) % 100:02}"
            for key, name in names.items()
        }
        return Result({"mobiles": found, "complete": True})

    def people(self, domain, role, limit):
        return Result({"ids": [role]})

    def employment(self, name, company, person_id):
        return Result(
            {
                "job": {
                    "name": name,
                    "company": company,
                    "title": "Test role",
                    "person_id": person_id,
                }
            }
        )

    def work_email(self, person_id, domain):
        return Result({"contact": self.person(domain, person_id, "apollo")})

    def arrival(self, person_id, domain):
        return self.employment("Test Contact", domain, person_id)

    def person(self, domain, role, source):
        return {
            "name": "Test Contact",
            "email": f"test-{self.number(domain + role)}@example.invalid",
            "title": role,
            "source": source,
            "confidence": 100,
        }

    def companies(self, filters):
        start = (filters["page"] - 1) * filters["per_page"]
        size = filters.get("organization_num_employees_ranges", ["1,1000"])[0]
        return Result(
            {
                "companies": [
                    {
                        "domain": f"sample-{i}.invalid",
                        "name": f"Sample {i}",
                        "industry": filters.get(
                            "organization_industries", ["Software"]
                        )[0],
                        "location": filters.get(
                            "organization_locations", ["Test city"]
                        )[0],
                        "employees": size.split(",")[0],
                        "funding": filters.get("total_funding_range", {}).get("min", 0),
                    }
                    for i in range(start, start + filters["per_page"])
                ]
            }
        )

    def search(self, query):
        return Result(
            {"results": [{"url": "https://example.invalid/" + content_hash(query)}]}
        )

    def fetch(self, url):
        return Result({"text": f"Synthetic test record {self.number(url)}"})

    def chat(self, provider, model, prompt):
        context = json.loads(prompt[prompt.index("{") :])
        if context.get("task") == "ask_table":
            return Result({"json": {"answer": "count"}})
        if context.get("task") == "read_rows":
            return Result({"json": {"answer": "Test answer", "rows": [1]}})
        if context.get("task") == "propose_recipe":
            return Result(
                {
                    "json": {
                        "version": 1,
                        "columns": [
                            {
                                "definition": {
                                    "name": "goal_match",
                                    "input_field": "domain",
                                    "prompt": context["goal"],
                                    "value_type": "bool",
                                    "source": "web",
                                    "checker": True,
                                }
                            }
                        ],
                    }
                }
            )
        if "quote" in context and "answer" in context:
            return Result(
                {"json": {"supported": True, "reason": "Synthetic source check"}}
            )
        n = self.number(prompt)
        if context.get("task") == "calculation":
            name = context["columns"][0]
            made = {"formula": 'JOIN("Sample ", {{' + name + "}})", "value_type": "string"}
            return Result({"json": made})
        if context.get("task") == "ai_column":
            low = context.get("lowest", 0)
            value = {
                "number": low + n % (context.get("highest", low + 100) - low + 1),
                "bool": bool(n % 2),
                "date": "2026-01-01",
                "string": "Test answer",
                "list": ["Test answer"],
            }[context["type"]]
            if "choices" in context:
                value = context["choices"][n % len(context["choices"])]
            return Result({"json": {"missing": [], "value": value}})
        if "questions" in context:
            page = context["pages"][0]
            proof = {"source_url": page["url"], "quote": page["text"]}
            return Result(
                {
                    "json": {
                        q["name"]: {
                            "value": self.http(q["name"] + page["url"], q["type"]),
                            **proof,
                        }
                        for q in context["questions"]
                    }
                }
            )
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
