"""Serve the operations over MCP.

python -m clients.server          local agents, over stdio
python -m clients.server --http   remote agents, over streamable HTTP

Over HTTP the API decides who a token belongs to. This server stores no tokens:
it asks GET /v1/me, then forwards the caller's own token on every call.
"""

import argparse
import ipaddress
import os

import httpx
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

from clients import actions


class ApiTokens:
    def __init__(self, transport=None):
        self.transport = transport

    async def verify_token(self, token: str) -> AccessToken | None:
        async with httpx.AsyncClient(
            base_url=actions.api_url(), timeout=10, transport=self.transport
        ) as client:
            response = await client.get(
                "/v1/me", headers={"Authorization": "Bearer " + token}
            )
        if response.status_code != 200:
            return None
        me = response.json()
        return AccessToken(
            token=token,
            client_id=str(me["workspace_id"]),
            scopes=me.get("scopes", []),
        )


def caller_token():
    access = get_access_token()
    return access.token if access else None


def build(http=False, verifier=None):
    if not http:
        server = FastMCP("Open Prospect")
    else:
        bind = os.getenv("OPENCLAY_MCP_BIND", "127.0.0.1")
        options = {
            "host": bind,
            "port": int(os.getenv("OPENCLAY_MCP_PORT", "8001")),
            "stateless_http": True,
            "transport_security": TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=os.getenv(
                    "OPENCLAY_MCP_HOSTS", "localhost:*,127.0.0.1:*"
                ).split(","),
                allowed_origins=[
                    o for o in os.getenv("OPENCLAY_MCP_ORIGINS", "").split(",") if o
                ],
            ),
        }
        if os.getenv("OPENCLAY_AUTH", "on") == "off":
            if bind != "localhost" and not ipaddress.ip_address(bind).is_loopback:
                raise SystemExit("OPENCLAY_AUTH=off serves MCP on a loopback address only")
        else:
            public = os.environ["OPENCLAY_MCP_URL"]
            options.update(
                token_verifier=verifier or ApiTokens(),
                auth=AuthSettings(
                    issuer_url=os.getenv("OPENCLAY_AUTH_ISSUER", public),
                    resource_server_url=public,
                    # Access keys are issued by the API for its workspaces, not per resource.
                    validate_token_resource=False,
                ),
            )
            actions.token_source = caller_token
        server = FastMCP("Open Prospect", **options)
    destructive = {
        actions.merge_rows,
        actions.delete_rows,
        actions.delete_column,
        actions.delete_view,
        actions.delete_column_group,
    }
    for operation in actions.operations:
        annotations = (
            ToolAnnotations(destructiveHint=True, readOnlyHint=False)
            if operation in destructive else None
        )
        server.add_tool(operation, annotations=annotations)
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="python -m clients.server")
    parser.add_argument("--http", action="store_true", help="Serve remote agents")
    http = parser.parse_args().http
    build(http).run(transport="streamable-http" if http else "stdio")
