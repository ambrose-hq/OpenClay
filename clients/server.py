"""Run with python -m clients.server over stdio."""

from mcp.server.fastmcp import FastMCP

from clients.actions import operations

server = FastMCP("OpenClay")
for operation in operations:
    server.add_tool(operation)

if __name__ == "__main__":
    server.run(transport="stdio")
