#!/usr/bin/env python3
"""Block files over 5,000 tokens (tokens = bytes / 4).

Checks staged files (--staged) or every tracked file (default).
Skips binaries and anything .gitattributes marks linguist-generated or
linguist-vendored.
"""

from __future__ import annotations

import subprocess
import sys

MAX_TOKENS = 5000


def git(*args: str) -> bytes:
    return subprocess.run(["git", *args], check=True, capture_output=True).stdout


def main(argv: list[str]) -> int:
    if argv == ["--staged"]:
        listed = git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z")
    elif not argv:
        listed = git("ls-files", "-z")
    else:
        print("usage: scripts/check_file_size.py [--staged]", file=sys.stderr)
        return 2

    failed = []
    for raw in listed.split(b"\0"):
        if not raw:
            continue
        path = raw.decode("utf-8", "surrogateescape")
        attrs = git("check-attr", "linguist-generated", "linguist-vendored", "--", path)
        if any(line.endswith((b": set", b": true")) for line in attrs.splitlines()):
            continue
        blob = git("cat-file", "blob", f":{path}")
        if b"\0" in blob[:8000]:  # binary
            continue
        tokens = len(blob) // 4
        if tokens > MAX_TOKENS:
            failed.append(f"  {path}  (~{tokens} tokens)")

    if not failed:
        return 0

    print(
        f"file size: these files exceed {MAX_TOKENS} tokens "
        f"(bytes/4, so ~{MAX_TOKENS * 4} bytes):\n\n"
        + "\n".join(failed)
        + "\n\n"
        "Split each file before committing:\n"
        "  1. Find the seams: group the file's contents by responsibility (one concept,\n"
        "     type, or feature per group). Don't cut at an arbitrary line count.\n"
        "  2. Move each group into its own file next to the original, named for what it\n"
        "     holds (e.g. orders.ts -> orders/pricing.ts, orders/validation.ts).\n"
        "  3. Keep the original path as the public entry point: have it import from or\n"
        "     re-export the new files, so callers need no changes.\n"
        "  4. For Markdown/docs: keep a short overview in the original and move each\n"
        "     large section into its own file, linked from the overview.\n"
        "  5. Update imports/links, run the tests, then: git add -A && git commit\n"
        "  6. Aim for each new file well under the limit (~3,000 tokens) to leave headroom.\n\n"
        "If the file is not hand- or agent-authored (lockfile, codegen, vendored), mark\n"
        "it in .gitattributes instead of splitting it:\n"
        "  path/to/file linguist-generated",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
