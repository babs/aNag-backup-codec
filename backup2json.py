#!/usr/bin/env python3
"""Convert an aNag preferences backup (.bak) to hybrid JSON.

Backup line format (one entry per line):
    <type><base64(key)>:<value>

Where <type> is:
    b  -> boolean, value is "1" or "0"
    i  -> integer, value is decimal ASCII
    s  -> string,  value is base64-encoded UTF-8

Output JSON shape:
    {
      "format": 1,
      "preferences": { "<key>": {"type": "<t>", "value": <v>}, ... },
      "servers": [ {"id": "...", "url": "...", ...}, ... ],
      "orphan_servers": [ "<id>", ... ]
    }
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import sys
from collections import defaultdict
from pathlib import Path


TYPE_NAMES = {"b": "boolean", "i": "integer", "s": "string"}

SERVER_PREFIX = "Server__"

# Java's Integer.parseInt accepts ASCII digits with optional `+`/`-` and rejects
# whitespace and Unicode digits. Match that strictness on read.
INT_RE = re.compile(r"[+-]?\d+", re.ASCII)

# Field name -> (expected backup type, JSON-native type)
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


def parse_line(line: str, lineno: int) -> tuple[str, str, object]:
    if len(line) < 2 or ":" not in line:
        raise ValueError(f"line {lineno}: malformed entry: {line!r}")

    t = line[0]
    if t not in TYPE_NAMES:
        raise ValueError(f"line {lineno}: unknown type prefix {t!r}")

    sep = line.index(":")
    key = base64.b64decode(line[1:sep], validate=True).decode("utf-8")
    raw = line[sep + 1 :]

    if t == "b":
        if raw not in ("0", "1"):
            raise ValueError(f"line {lineno}: invalid boolean value {raw!r}")
        value: object = raw == "1"
    elif t == "i":
        if not INT_RE.fullmatch(raw):
            raise ValueError(f"line {lineno}: invalid integer value {raw!r}")
        value = int(raw)
    else:
        value = base64.b64decode(raw, validate=True).decode("utf-8")

    return TYPE_NAMES[t], key, value


def split_server_key(key: str) -> tuple[str, str] | None:
    if not key.startswith(SERVER_PREFIX):
        return None
    rest = key[len(SERVER_PREFIX) :]
    idx = rest.rfind("__")
    if idx < 0:
        return None
    server_id, field = rest[:idx], rest[idx + 2 :]
    if field not in SERVER_FIELDS:
        return None
    return server_id, field


def convert(src: Path, dst: Path | None) -> None:
    prefs: dict[str, dict[str, object]] = {}
    servers: dict[str, dict[str, object]] = defaultdict(dict)

    with src.open("r", encoding="utf-8") as f:
        for lineno, line in enumerate(f, start=1):
            line = line.rstrip("\r\n")
            if not line.strip():
                continue
            try:
                type_name, key, value = parse_line(line, lineno)
            except ValueError as e:
                print(f"warning: skipping {e}", file=sys.stderr)
                continue

            split = split_server_key(key)
            if split is not None:
                server_id, field = split
                expected = SERVER_FIELDS[field]
                if type_name != expected:
                    print(
                        f"warning: line {lineno}: server field {key!r} has "
                        f"type {type_name}, expected {expected} — kept in 'preferences'",
                        file=sys.stderr,
                    )
                    prefs[key] = {"type": type_name, "value": value}
                    continue
                if field in servers[server_id]:
                    print(
                        f"warning: duplicate server field {key!r} (line {lineno})",
                        file=sys.stderr,
                    )
                servers[server_id][field] = value
                continue

            if key in prefs:
                print(
                    f"warning: duplicate key {key!r} (line {lineno})", file=sys.stderr
                )
            prefs[key] = {"type": type_name, "value": value}

    full_servers: list[dict[str, object]] = []
    orphans: list[str] = []
    for sid in sorted(servers.keys()):
        fields = servers[sid]
        # Drop redundant `name` (always equals id) when consistent.
        name_val = fields.pop("name", None)
        if name_val is not None and name_val != sid:
            print(
                f"warning: server {sid!r} has divergent name field {name_val!r} — kept",
                file=sys.stderr,
            )
            fields["name"] = name_val

        # Orphan: only `type` field present.
        if fields.keys() == {"type"}:
            orphans.append(sid)
            continue

        entry: dict[str, object] = {"id": sid}
        for f in (
            "name",  # only present when divergent from id (see pop+restore above)
            "url",
            "username",
            "password",
            "type",
            "enabled",
            "insecurecert",
            "quickauth",
        ):
            if f in fields:
                entry[f] = fields[f]
        # Make password skipping explicit. (split_server_key restricts `fields`
        # to known SERVER_FIELDS, so the loop above is exhaustive.)
        entry.setdefault("password", None)
        full_servers.append(entry)

    payload: dict[str, object] = {
        "format": 1,
        "preferences": dict(sorted(prefs.items())),
        "servers": full_servers,
    }
    if orphans:
        payload["orphan_servers"] = orphans

    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"

    if dst is None:
        sys.stdout.write(text)
    else:
        dst.write_text(text, encoding="utf-8", newline="\n")


def main() -> int:
    p = argparse.ArgumentParser(
        description="Convert an aNag preferences backup (.bak) to hybrid JSON."
    )
    p.add_argument("input", type=Path, help="path to .bak file")
    p.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="output JSON file (default: stdout)",
    )
    args = p.parse_args()

    try:
        convert(args.input, args.output)
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
