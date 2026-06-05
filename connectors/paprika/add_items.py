#!/usr/bin/env python3
"""Smoke-test CLI for paprika-bridge.

Usage:
  PAPRIKA_EMAIL=... PAPRIKA_PASSWORD=... ./add_items.py "milk" "eggs"
  printf 'milk\\neggs\\n' | PAPRIKA_EMAIL=... PAPRIKA_PASSWORD=... ./add_items.py -

For the SMS-bridge flow on Hermes, import `paprika` directly and call
`paprika.login()` + `paprika.add()` from the message handler.
"""

from __future__ import annotations

import os
import sys

import paprika


def main(argv: list[str]) -> int:
    email = os.environ.get("PAPRIKA_EMAIL")
    password = os.environ.get("PAPRIKA_PASSWORD")
    if not email or not password:
        print(
            "error: set PAPRIKA_EMAIL and PAPRIKA_PASSWORD (see .env.example)",
            file=sys.stderr,
        )
        return 2

    if not argv:
        print(
            "usage: add_items.py <item> [<item> ...]   "
            "or: add_items.py -    (- reads names from stdin, one per line)",
            file=sys.stderr,
        )
        return 2

    names = sys.stdin.read().splitlines() if argv == ["-"] else argv

    token = paprika.login(email, password)
    print(f"auth ok ({len(token)}-char token)", file=sys.stderr)

    res = paprika.push_items(token, [paprika.build_item(n) for n in names if n.strip()])
    print(f"push: {res}", file=sys.stderr)

    try:
        paprika.notify(token)
        print("notify ok", file=sys.stderr)
    except paprika.PaprikaError as e:
        print(f"notify failed (non-fatal): {e}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
