#!/usr/bin/env python3
"""Fail if a Go package imports a module-internal package it is not allowed to.

Runs `go list` on <pkg>/... and checks every import inside the current module
against an allow-list. Standard-library and third-party imports are not
checked here (use golangci depguard for those).

Edges file: one allowed edge per line, `<importer> <imported>`. Paths are
import paths, or start with `./` for paths relative to the module root.
A trailing `/...` matches the package and everything below it; `*` is a glob.
Lines starting with `#` are comments. A package may always import its own
subpackages.

    # internal/checkout/order may use cart, nothing else in the module
    ./internal/checkout/order       ./internal/checkout/cart
    ./internal/checkout/payments/... ./internal/checkout/order

Usage:
    check_go_edges.py <pkg-path> <edges-file>
"""

import subprocess
import sys
from fnmatch import fnmatch


def go(*args: str) -> str:
    proc = subprocess.run(["go", *args], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        print(f"[seamloop] go {' '.join(args)} failed:\n{proc.stderr}", file=sys.stderr)
        sys.exit(2)
    return proc.stdout


def expand(pattern: str, module: str) -> list[str]:
    if pattern.startswith("./"):
        pattern = module + "/" + pattern[2:].rstrip("/")
    if pattern.endswith("/..."):
        stem = pattern[:-4]
        return [stem, stem + "/*"]
    return [pattern]


def load_edges(path: str, module: str) -> list[tuple[list[str], list[str]]]:
    edges = []
    with open(path, encoding="utf-8") as fh:
        for n, raw in enumerate(fh, 1):
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) != 2:
                print(f"[seamloop] {path}:{n}: expected `<importer> <imported>`", file=sys.stderr)
                sys.exit(2)
            edges.append((expand(parts[0], module), expand(parts[1], module)))
    return edges


def allowed(src: str, dst: str, edges) -> bool:
    if dst.startswith(src + "/"):
        return True
    return any(
        any(fnmatch(src, s) for s in srcs) and any(fnmatch(dst, d) for d in dsts)
        for srcs, dsts in edges
    )


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    pkg, edges_file = sys.argv[1], sys.argv[2]
    # The target's own module (go list -m alone lists every go.work module).
    mods = go("list", "-f", "{{with .Module}}{{.Path}}{{end}}", f"{pkg.rstrip('/')}/...").split()
    if not mods:
        print(f"[seamloop] {pkg} is not in a Go module", file=sys.stderr)
        return 2
    module = mods[0]
    edges = load_edges(edges_file, module)

    listing = go("list", "-f", "{{.ImportPath}}{{range .Imports}} {{.}}{{end}}", f"{pkg.rstrip('/')}/...")
    bad = []
    for line in listing.splitlines():
        src, *imports = line.split()
        for dst in imports:
            if (dst == module or dst.startswith(module + "/")) and not allowed(src, dst, edges):
                bad.append(f"{src} -> {dst}")

    if bad:
        print("[seamloop] DEPENDENCY EDGE VIOLATION (not in the allow-list):")
        for b in bad:
            print(f"  - {b}")
        print("\nRemove the import or STOP and emit a Seam Escalation (contract mismatch).")
        return 1
    print(f"[seamloop] Dependency edges OK ({edges_file}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
