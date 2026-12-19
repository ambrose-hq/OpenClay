from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.responses import JSONResponse


def error(status, message, headers=None):
    code = {
        400: "bad_request",
        401: "unauthorized",
        403: "forbidden",
        404: "not_found",
        405: "method_not_allowed",
        409: "conflict",
        413: "too_large",
        422: "invalid_request",
        429: "rate_limited",
        502: "provider_error",
        503: "unavailable",
    }.get(status, "server_error" if status >= 500 else "request_error")
    return JSONResponse(
        {"code": code, "message": message, "detail": message}, status, headers=headers
    )


async def http_error(request, exc):
    if not request.url.path.startswith("/v1/"):
        return await http_exception_handler(request, exc)
    return error(
        exc.status_code,
        exc.detail if isinstance(exc.detail, str) else "Request failed",
        exc.headers,
    )


async def invalid(request, exc):
    if not request.url.path.startswith("/v1/"):
        return await request_validation_exception_handler(request, exc)
    return error(422, "Check the request fields and parameter types")
