"""Preserve array responses. Versioned collection reads provide the next offset."""

from typing import Annotated

from fastapi import Depends, Query, Request, Response


class Page:
    def __init__(
        self,
        request: Request,
        response: Response,
        limit: Annotated[int | None, Query(ge=1, le=500)] = None,
        offset: Annotated[int, Query(ge=0, le=2147483647)] = 0,
    ):
        self.limit = limit or (100 if request.url.path.startswith("/v1/") else None)
        self.offset = offset
        self.response = response

    def query(self, stmt):
        return stmt.offset(self.offset).limit(self.limit + 1 if self.limit else None)

    def trim(self, items):
        if self.limit and len(items) > self.limit:
            self.response.headers["X-Next-Offset"] = str(self.offset + self.limit)
            return items[: self.limit]
        return items


Paging = Annotated[Page, Depends()]
