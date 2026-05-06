#!/usr/bin/env python3
"""Convert a hybrid JSON dump (produced by backup2json.py) back to an aNag .bak file.

Output line format (one entry per line, LF-terminated):
    <type><base64(key)>:<value>

Where <type> is:
    b  -> boolean, value is "1" or "0"
    i  -> integer, value is decimal ASCII
    s  -> string,  value is base64-encoded UTF-8

Input JSON shape (see backup2json.py):
    {
      "format": 1,
      "preferences": { "<key>": {"type": "<t>", "value": <v>}, ... },
      "servers": [ {"id": "...", ...}, ... ],
      "orphan_servers": [ "<id>", ... ]
    }
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path


TYPE_PREFIX = {"boolean": "b", "integer": "i", "string": "s"}

SERVER_PREFIX = "Server__"

SERVER_FIELDS: dict[str, str] = {
    "name": "string",
    "url": "string",
    "username": "string",
    "password": "string",  # pragma: allowlist secret
    "enabled": "boolean",
    "insecurecert": "boolean",
    "quickauth": "boolean",
    "type": "integer",
}

# Order used for orphan stubs and as the canonical emit order.
SERVER_FIELD_ORDER = (
    "name",
    "url",
    "username",
    "password",
    "type",
    "enabled",
    "insecurecert",
    "quickauth",
)


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def encode_entry(key: str, type_name: str, value: object) -> str:
    if type_name not in TYPE_PREFIX:
        raise ValueError(f"key {key!r}: unknown type {type_name!r}")

    enc_key = b64(key.encode("utf-8"))

    if type_name == "boolean":
        if not isinstance(value, bool):
            raise ValueError(f"key {key!r}: expected bool, got {type(value).__name__}")
        return f"b{enc_key}:{'1' if value else '0'}"

    if type_name == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"key {key!r}: expected int, got {type(value).__name__}")
        return f"i{enc_key}:{value:d}"

    if not isinstance(value, str):
        raise ValueError(f"key {key!r}: expected str, got {type(value).__name__}")
    return f"s{enc_key}:{b64(value.encode('utf-8'))}"


def emit_server_lines(server: dict[str, object]) -> list[str]:
    sid = server.get("id")
    if not isinstance(sid, str) or not sid:
        raise ValueError(f"server entry missing 'id': {server!r}")

    # `name` is implicit from `id` unless explicitly provided.
    fields: dict[str, object] = {"name": sid}
    for k, v in server.items():
        if k == "id":
            continue
        if k not in SERVER_FIELDS:
            raise ValueError(f"server {sid!r}: unknown field {k!r}")
        fields[k] = v

    lines: list[str] = []
    for fname in SERVER_FIELD_ORDER:
        if fname not in fields:
            continue
        val = fields[fname]
        if val is None:
            # Explicit null = field skipped (e.g. password when skipPasswords=true).
            continue
        ftype = SERVER_FIELDS[fname]
        key = f"{SERVER_PREFIX}{sid}__{fname}"
        lines.append(encode_entry(key, ftype, val))
    return lines


def emit_orphan_lines(sid: str) -> list[str]:
    # Mirror the original stub form: only `Server__<id>__type:0`.
    key = f"{SERVER_PREFIX}{sid}__type"
    return [encode_entry(key, "integer", 0)]


def convert(src: Path, dst: Path | None) -> None:
    payload = json.loads(src.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("expected top-level JSON object")

    prefs = payload.get("preferences", {})
    if not isinstance(prefs, dict):
        raise ValueError("'preferences' must be an object")

    servers = payload.get("servers", [])
    if not isinstance(servers, list):
        raise ValueError("'servers' must be a list")

    orphans = payload.get("orphan_servers", [])
    if not isinstance(orphans, list):
        raise ValueError("'orphan_servers' must be a list")

    lines: list[str] = []

    for key, spec in prefs.items():
        if not isinstance(spec, dict) or "type" not in spec or "value" not in spec:
            raise ValueError(f"preferences[{key!r}]: expected {{'type', 'value'}}")
        lines.append(encode_entry(key, spec["type"], spec["value"]))

    for srv in servers:
        if not isinstance(srv, dict):
            raise ValueError(
                f"servers entry must be an object, got {type(srv).__name__}"
            )
        lines.extend(emit_server_lines(srv))

    for sid in orphans:
        if not isinstance(sid, str):
            raise ValueError(
                f"orphan_servers entry must be string, got {type(sid).__name__}"
            )
        lines.extend(emit_orphan_lines(sid))

    out = "\n".join(lines) + "\n"

    if dst is None:
        sys.stdout.write(out)
    else:
        dst.write_text(out, encoding="utf-8", newline="\n")


def main() -> int:
    p = argparse.ArgumentParser(
        description="Convert a hybrid JSON dump back to an aNag .bak file."
    )
    p.add_argument("input", type=Path, help="path to JSON file")
    p.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="output .bak file (default: stdout)",
    )
    args = p.parse_args()

    try:
        convert(args.input, args.output)
    except (OSError, ValueError, json.JSONDecodeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
