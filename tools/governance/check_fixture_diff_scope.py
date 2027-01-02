"""Fail-closed path-scope guard for sealed fixture-only workflows."""
from __future__ import annotations

import argparse
import sys


def violations(paths: list[str], fixture_prefix: str, forbidden_prefixes: list[str]) -> list[str]:
    if not paths or any(not path.strip() for path in paths):
        raise ValueError("changed-path input is empty or malformed")
    if not any(path.startswith(fixture_prefix) for path in paths):
        return []
    return [
        path
        for path in paths
        if any(path.startswith(prefix) for prefix in forbidden_prefixes)
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture-prefix", required=True)
    parser.add_argument("--forbid-prefix", action="append", required=True)
    args = parser.parse_args()
    raw = sys.stdin.read()
    paths = raw.splitlines()
    try:
        blocked = violations(paths, args.fixture_prefix, args.forbid_prefix)
    except ValueError as exc:
        print(f"fixture diff guard could not be evaluated: {exc}", file=sys.stderr)
        return 2
    if blocked:
        for path in blocked:
            print(f"fixture diff invariant rejected protected path: {path}", file=sys.stderr)
        return 1
    print("fixture diff scope invariant: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
