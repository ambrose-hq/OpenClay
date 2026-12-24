"""Command line entry point for the same operations exposed through MCP."""

import argparse
import inspect
import json
import time
from pathlib import Path
from typing import get_args, get_origin

import httpx

from clients import actions


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m clients")
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit a JSON value including CSV as a JSON string",
    )
    commands = parser.add_subparsers(required=True)
    for op in actions.operations:
        name = op.__name__.replace("_", "-")
        cmd = commands.add_parser(name, help=op.__doc__)
        cmd.set_defaults(operation=op)
        for key, param in inspect.signature(op).parameters.items():
            kind = param.annotation
            if type(None) in get_args(kind):
                kind = next(arg for arg in get_args(kind) if arg is not type(None))
            converter = (
                json.loads
                if kind in (dict, bool) or get_origin(kind) in (dict, list)
                else int
                if kind is int
                else str
            )
            if key == "csv_text":
                cmd.add_argument("--file", dest=key, required=True, type=Path)
            else:
                cmd.add_argument(
                    "--" + key.replace("_", "-"),
                    dest=key,
                    type=converter,
                    required=param.default is inspect.Parameter.empty,
                    default=param.default,
                )
        if op is actions.run:
            cmd.add_argument("--wait", action="store_true")
        if op is actions.export:
            cmd.add_argument("--output", type=Path)
    args = vars(parser.parse_args(argv))
    operation = args.pop("operation")
    machine = args.pop("json")
    wait = args.pop("wait", False)
    output = args.pop("output", None)
    try:
        if "csv_text" in args:
            args["csv_text"] = args["csv_text"].read_text(encoding="utf-8-sig")
        result = operation(**args)
        if wait:
            deadline = time.monotonic() + 600
            while result["status"] == "running":
                if time.monotonic() > deadline:
                    raise ValueError(
                        f"Run {result['id']} still active after ten minutes"
                    )
                time.sleep(0.5)
                result = actions.status(result["id"])
        if output:
            output.write_text(result, encoding="utf8", newline="")
            result = {"output": str(output)}
    except (httpx.HTTPError, ValueError, OSError, TypeError) as exc:
        parser.exit(
            1, (json.dumps({"error": str(exc)}) if machine else str(exc)) + "\n"
        )
    if isinstance(result, str) and not machine:
        print(result, end="")
    else:
        print(json.dumps(result, indent=None if machine else 2))


if __name__ == "__main__":
    main()
