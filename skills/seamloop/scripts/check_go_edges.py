#!/usr/bin/env python3
"""Check a Go target against the seamloop map: feature structure and import edges.

The map (the `--edges FILE` of verify_component.sh) has three kinds of
declaration and the import edges. Paths are import paths, or start with `./`
for paths relative to the module root. `#` starts a comment.

    feature checkout ./internal/checkout             # a feature and its root
    component ./internal/checkout/cart core         # one package under that root
    component ./internal/checkout/payments adapter
    effect github.com/openai/openai-go             # only adapters may import this

    ./internal/checkout/order ./internal/checkout/cart  # allowed edge: importer imported
    ./internal/checkout/payments/... ./internal/checkout/order

On an edge, a trailing `/...` matches the package and everything below it, and
`*` is a glob. A package may always import its own subpackages.

Kinds: `core` and `facade` import no effect and no adapter and declare at most
3 Ports (interfaces); `adapter` owns an effect; `wire` is the composition root.

What fails:
  - the target is under no feature in the map
  - under a feature root, a package with code is not a declared component
  - a feature declares no core or facade
  - a core or facade imports an effect (the standard library's file, process,
    network and storage packages, or an `effect` line), an adapter or a wire;
    a core imports a facade
  - a core or facade declares more than 3 interfaces
  - with --strict, a declared component under the target has no code yet
  - a package under the target imports a module-internal package that is not
    an allowed edge

Usage:
    check_go_edges.py <pkg-path> <map-file> [--strict]
"""

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from fnmatch import fnmatch

MAX_PORTS = 3
KINDS = ("core", "adapter", "facade", "wire")
EFFECT_FREE = ("core", "facade")

# Standard-library packages that reach outside the process: files, processes,
# sockets, storage, native code. `os`, `net/http`, `syscall` and `database/sql`
# cover their subpackages; `net/url` and `net/mail` stay pure. Third-party ones
# (LLM SDKs, drivers) are `effect` lines in the map.
EFFECT_TREES = ("os", "net/http", "syscall", "database/sql", "log/syslog", "runtime/cgo")
EFFECT_ONLY = ("C", "net", "net/rpc", "net/smtp", "database/driver", "plugin")

PORT = re.compile(r"^\s*type\s+(\w+)(?:\[[^\]]*\])?\s+interface\b", re.M)
LIST = '{{.ImportPath}}\t{{.Dir}}\t{{join .GoFiles ","}}\t{{join .CgoFiles ","}}\t{{join .Imports " "}}{{if .Error}}\tERR:{{.Error.Err}}{{end}}'
LOAD_ERRORS: list[str] = []


def die(msg: str) -> None:
    print(f"[seamloop] {msg}", file=sys.stderr)
    sys.exit(2)


def go(*args: str) -> str:
    proc = subprocess.run(["go", *args], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        print(f"[seamloop] go {' '.join(args)} failed:\n{proc.stderr}", file=sys.stderr)
        sys.exit(2)
    return proc.stdout


@dataclass
class Package:
    import_path: str
    dir: str
    code: list[str]  # non-test Go files
    imports: list[str]


def packages(pattern: str) -> list[Package]:
    """Packages under a pattern; ones that fail to load are listed with what is known."""
    proc = subprocess.run(
        ["go", "list", "-e", "-race", "-f", LIST, pattern], capture_output=True, text=True, check=False
    )
    found = []
    for line in proc.stdout.splitlines():
        imp, d, gofiles, cgofiles, imports, err = (line.split("\t") + [""] * 6)[:6]
        if err.startswith("ERR:"):
            LOAD_ERRORS.append(f"{imp}: {err[4:]}")
        files = [f for f in gofiles.split(",") if f] + [f for f in cgofiles.split(",") if f]
        found.append(Package(imp, d, files, imports.split()))
    return found


@dataclass
class Feature:
    name: str
    root: str
    components: dict[str, str] = field(default_factory=dict)  # import path -> kind


@dataclass
class Map:
    features: list[Feature] = field(default_factory=list)
    effects: list[str] = field(default_factory=list)  # extra import paths only adapters may import
    edges: list[tuple[list[str], list[str]]] = field(default_factory=list)


def short(path: str, module: str) -> str:
    """Module-internal paths as written in the map."""
    return "./" + path[len(module) + 1:] if path.startswith(module + "/") else path


def expand_one(path: str, module: str, where: str) -> str:
    """A single package path from the map, as an import path."""
    if path == "./":
        return module
    if path.startswith("./"):
        path = module + "/" + path[2:].rstrip("/")
    if path.endswith("/...") or "*" in path:
        die(f"{where}`{path}` must name one package")
    return path


def expand(pattern: str, module: str) -> list[str]:
    if pattern.startswith("./"):
        pattern = module + "/" + pattern[2:].rstrip("/")
    if pattern.endswith("/..."):
        stem = pattern[:-4]
        return [stem, stem + "/*"]
    return [pattern]


def load_map(path: str, module: str) -> Map:
    m = Map()
    feature: Feature | None = None
    owner: dict[str, str] = {}  # component -> feature, to refuse a package in two features
    try:
        with open(path, encoding="utf-8") as fh:
            lines = list(enumerate(fh, 1))
    except OSError as e:
        die(f"cannot read map {path}: {e.strerror}")
    for n, raw in lines:
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        at = f"{path}:{n}: "
        if parts[0] == "feature":
            if len(parts) != 3:
                die(at + "expected `feature <name> <root>`")
            feature = Feature(parts[1], expand_one(parts[2], module, at))
            m.features.append(feature)
        elif parts[0] == "component":
            if len(parts) != 3:
                die(at + "expected `component <pkg> <kind>`")
            if feature is None:
                die(at + "a component comes after a `feature <name> <root>` line")
            kind = parts[2]
            if kind not in KINDS:
                die(at + f"unknown kind '{kind}' (one of: {', '.join(KINDS)})")
            imp = expand_one(parts[1], module, at)
            if imp != feature.root and not imp.startswith(feature.root + "/"):
                die(at + f"{parts[1]} is not under the root of feature '{feature.name}'")
            if imp in owner:
                die(at + f"{parts[1]} is already a component of feature '{owner[imp]}'")
            owner[imp] = feature.name
            feature.components[imp] = kind
        elif parts[0] == "effect":
            if len(parts) != 2:
                die(at + "expected `effect <import-path>`")
            m.effects.append(expand_one(parts[1], module, at))
        else:
            if len(parts) != 2:
                die(at + "expected `<importer> <imported>`")
            m.edges.append((expand(parts[0], module), expand(parts[1], module)))
    return m


def is_effect(imp: str, extra: list[str]) -> bool:
    return imp in EFFECT_ONLY or any(
        imp == e or imp.startswith(e + "/") for e in (*EFFECT_TREES, *extra)
    )


def overlaps(a: str, b: str) -> bool:
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def allowed(src: str, dst: str, edges) -> bool:
    if dst.startswith(src + "/"):
        return True
    return any(
        any(fnmatch(src, s) for s in srcs) and any(fnmatch(dst, d) for d in dsts)
        for srcs, dsts in edges
    )


def ports(pkg: Package) -> list[str]:
    """Interfaces declared in a package's non-test files: the Ports it consumes."""
    names = []
    for name in pkg.code:
        with open(os.path.join(pkg.dir, name), encoding="utf-8", errors="replace") as fh:
            names += PORT.findall(fh.read())
    return names


def edge_errors(pkg: str, module: str, m: Map) -> list[str]:
    errors = []
    for p in packages(f"{pkg}/..."):
        for dst in p.imports:
            if (dst == module or dst.startswith(module + "/")) and not allowed(p.import_path, dst, m.edges):
                errors.append(f"import edge not in the map: {short(p.import_path, module)} -> {short(dst, module)}")
    return errors


def structure_errors(m: Map, module: str, target: str, strict: bool) -> list[str]:
    errors = []
    kinds = {imp: k for f in m.features for imp, k in f.components.items()}
    touched = [f for f in m.features if overlaps(f.root, target)]
    # Features may share one root (a flat internal/): any of them may declare a package under it.
    declared: dict[str, set[str]] = {}
    for f in m.features:
        declared.setdefault(f.root, set()).update(f.components)
    if not touched:
        return [
            f"{short(target, module)} is under no feature in the map: add `feature <name> <root>` "
            "and a `component <pkg> <kind>` line for each package with code under it"
        ]
    for f in touched:
        under = {p.import_path: p for p in packages(f"{f.root}/...")}
        built = {imp for imp, p in under.items() if p.code}
        for imp in sorted(built - declared[f.root]):
            errors.append(
                f"{short(imp, module)} has code under {short(f.root, module)} but is not a component in "
                "the map; declare it (`component <pkg> <kind>`) or move the code into a declared component"
            )
        if not any(k in EFFECT_FREE for k in f.components.values()):
            errors.append(
                f"feature '{f.name}' declares no core or facade; every feature keeps its decisions "
                "in an effect-free component"
            )
        pending = sorted(imp for imp in f.components if imp not in built)
        # --strict covers the target: one slice, or the whole feature at its root.
        due = [imp for imp in pending if strict and (imp == target or imp.startswith(target + "/"))]
        if due:
            errors.append(f"feature '{f.name}': declared but not built: {', '.join(short(imp, module) for imp in due)}")
        later = [imp for imp in pending if imp not in due]
        if later:
            print(f"[seamloop]   feature '{f.name}', not built yet: {', '.join(short(imp, module) for imp in later)}")
        for imp, kind in sorted(f.components.items()):
            p = under.get(imp)
            if kind not in EFFECT_FREE or p is None or not p.code:
                continue
            for dst in p.imports:
                if is_effect(dst, m.effects):
                    errors.append(
                        f"{short(imp, module)} is a {kind} but imports the effect {dst}; "
                        "move the effect into an adapter and take it through a Port"
                    )
                elif kinds.get(dst) in ("adapter", "wire"):
                    errors.append(
                        f"{short(imp, module)} is a {kind} but imports the {kinds[dst]} {short(dst, module)}; "
                        "a component owns its Ports and the composition root injects the adapters"
                    )
                elif kind == "core" and kinds.get(dst) == "facade":
                    errors.append(
                        f"{short(imp, module)} is a core but imports the facade {short(dst, module)}; "
                        "shared types belong in a core"
                    )
            found = ports(p)
            if len(found) > MAX_PORTS:
                errors.append(
                    f"{short(imp, module)} is a {kind} with {len(found)} Ports ({', '.join(found)}); "
                    f"the cap is {MAX_PORTS}: split it into components"
                )
    return list(dict.fromkeys(errors))


def main() -> int:
    ap = argparse.ArgumentParser(description="Go feature structure and import edges.")
    ap.add_argument("pkg", help="package path, e.g. ./internal/checkout/order")
    ap.add_argument("map", help="the seamloop map")
    ap.add_argument("--strict", action="store_true", help="every declared component under the target must have code")
    args = ap.parse_args()
    pkg = args.pkg.rstrip("/")
    if pkg.endswith("/..."):
        pkg = pkg[:-4] or "."

    # The target's own module (go list -m alone lists every go.work module).
    mods = sorted({m for m in go("list", "-e", "-f", "{{with .Module}}{{.Path}}{{end}}", f"{pkg}/...").split() if m})
    if not mods:
        print(f"[seamloop] {pkg} is not in a Go module", file=sys.stderr)
        return 2
    if len(mods) > 1:
        print(f"[seamloop] {pkg} spans multiple modules ({', '.join(mods)}): run the gate per "
              "module — one map file per module", file=sys.stderr)
        return 2
    module = mods[0]
    m = load_map(args.map, module)
    target = expand_one("./", module, "") if pkg == "." else expand_one(pkg, module, "")

    errors = edge_errors(pkg, module, m) + structure_errors(m, module, target, args.strict)
    for e in sorted(set(LOAD_ERRORS)):
        if args.strict:
            errors.append(f"failed to load package: {e}")
        else:
            print(f"[seamloop]   WARNING: failed to load package: {e}")
    if errors:
        print("[seamloop] MAP VIOLATION (feature structure or import edges):")
        for e in errors:
            print(f"  - {e}")
        print("\nFix the code, not the gate. Changing the map or a committed Port is a human "
              "decision: STOP and emit a Seam Escalation (contract mismatch) with the "
              "proposed diff.")
        return 1
    print(f"[seamloop] Feature structure and dependency edges OK ({args.map}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
