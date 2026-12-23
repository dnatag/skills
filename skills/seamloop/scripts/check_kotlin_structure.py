#!/usr/bin/env python3
"""Check a Kotlin target against the seamloop map: feature structure and import edges.

The Kotlin twin of check_go_edges.py: same map, same laws, no Go toolchain.
Scanning is purely from the file system, so it runs without Gradle.

The target is a package prefix (`com.acme.checkout`). The map's paths are
package names; a trailing `/...` on an edge still means "the package and
everything below it". Files in test source sets (`src/test`, `src/androidTest`,
`src/jvmTest`, ...) and `*Test.kt` / `*IT.kt` files are ignored, and so is
everything under `build/` and friends.

Map, declarations and laws are the same as in check_go_edges.py:

    feature checkout com.acme.checkout
    component com.acme.checkout.cart core
    component com.acme.checkout.payments adapter
    effect okhttp3

    com.acme.checkout.order com.acme.checkout.cart
    com.acme.checkout.payments/... com.acme.checkout.order

What fails:
  - the target is under no feature in the map
  - under a feature root, a package with code is not a declared component
  - a feature declares no core or facade
  - a core or facade imports an effect (`java.io`, `java.net`, `okhttp3`, an
    `effect` line, or one used inline), an adapter or a wire; a core imports a
    facade
  - a core or facade declares more than 3 interfaces
  - with --strict, a declared component under the target has no code yet
  - a package under the target imports a package under a feature root that is
    not an allowed edge

Usage:
    check_kotlin_structure.py <package-prefix> <map-file> [--strict]
"""

import argparse
import os
import re
import sys
from dataclasses import dataclass, field
from fnmatch import fnmatch

MAX_PORTS = 3
KINDS = ("core", "adapter", "facade", "wire")
EFFECT_FREE = ("core", "facade")

# JVM packages that reach outside the process, plus the common effect SDKs.
# Everything else goes into the map as an `effect` line.
EFFECTS = (
    "java.io", "java.net", "java.nio.file", "java.nio.channels", "java.sql",
    "javax.sql", "javax.net", "java.rmi", "java.lang.ProcessBuilder",
    "java.lang.Runtime", "okhttp3", "retrofit2", "io.ktor.client",
    "org.http4k.client", "com.squareup.okhttp3", "software.amazon.awssdk",
    "com.google.cloud", "io.lettuce.core", "redis.clients.jedis", "org.mongodb",
    "org.postgresql", "com.mysql.cj", "org.jetbrains.exposed.sql",
    "android.database", "android.net", "android.hardware", "android.location",
)
INLINE_EFFECTS = {
    "java.io": re.compile(r"\bjava\.io\."),
    "java.net": re.compile(r"\bjava\.net\."),
    "java.sql": re.compile(r"\bjava\.sql\."),
    "java.nio.file": re.compile(r"\bjava\.nio\.file\."),
    "java.nio.channels": re.compile(r"\bjava\.nio\.channels\."),
    "java.lang.ProcessBuilder": re.compile(r"\bProcessBuilder\s*\("),
    "java.lang.Runtime": re.compile(r"\bRuntime\.getRuntime\s*\("),
}
KT_PORT = re.compile(
    r"^\s*(?:(?:public|internal|private|protected|abstract|sealed|open|fun|annotation)\s+)*"
    r"interface\s+(\w+)", re.M)
JAVA_PORT = re.compile(
    r"^\s*(?:(?:public|protected|private|abstract|sealed|static|final|strictfp)\s+)*"
    r"interface\s+(\w+)", re.M)
PACKAGE = re.compile(r"^\s*package\s+((?:[\w]+\.)+[\w]+)", re.M)
IMPORT = re.compile(r"^\s*import\s+((?:[\w]+\.)+[\w*]+)(?:\s+as\s+\w+)?", re.M)
SKIP_DIRS = {".git", ".gradle", ".idea", ".kotlin", "build", "bin", "out", "target", "node_modules", "dist"}
TEST_SEGMENTS = {
    "test", "tests", "androidtest", "androidunittest", "commontest", "jvmtest",
    "jstest", "nativetest", "iostest", "macostest", "tvostest", "watchostest",
    "wasmjstest", "wasm32test", "unit", "androidtestfixtures",
}
TEST_NAME = re.compile(r"(?:Tests?|IT|Spec)\.(?:kt|java)$")


def die(msg: str) -> None:
    print(f"[seamloop] {msg}", file=sys.stderr)
    sys.exit(2)


@dataclass
class Package:
    name: str
    dir: str
    code: list[str] = field(default_factory=list)  # non-test source files
    imports: set = field(default_factory=set)


def under(name: str, prefix: str) -> bool:
    return name == prefix or name.startswith(prefix + ".")


def resolve_imports(pkgs: dict) -> None:
    """Fold class and member imports (`a.b.c.D`) onto their package (`a.b.c`)."""
    known = set(pkgs)
    for p in pkgs.values():
        resolved = set()
        for imp in p.imports:
            cur = imp
            while "." in cur and cur not in known:
                cur = cur.rsplit(".", 1)[0]
            resolved.add(cur if cur in known else imp)
        p.imports = resolved


def scan(root: str) -> dict:
    """Package name -> files, imports and inline effect usage, from the file system."""
    pkgs: dict[str, Package] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if not name.endswith((".kt", ".java")):
                continue
            path = os.path.join(dirpath, name)
            segments = [s.lower() for s in os.path.relpath(path, root).split(os.sep)]
            is_test = bool(set(segments) & TEST_SEGMENTS) or TEST_NAME.search(name)
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            if is_test:
                continue
            m = PACKAGE.search(text)
            if not m:
                continue  # no package declaration: cannot attribute it
            pkg = m.group(1)
            p = pkgs.setdefault(pkg, Package(pkg, os.path.dirname(path)))
            p.code.append(path)
            p.imports |= {i[:-2].rstrip(".") if i.endswith(".*") else i for i in IMPORT.findall(text)}
            p.imports |= {e for e, rx in INLINE_EFFECTS.items() if rx.search(text)}
    return pkgs


def load_map(path: str) -> "Map":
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
            feature = Feature(parts[1], parts[2])
            m.features.append(feature)
        elif parts[0] == "component":
            if len(parts) != 3:
                die(at + "expected `component <pkg> <kind>`")
            if feature is None:
                die(at + "a component comes after a `feature <name> <root>` line")
            kind = parts[2]
            if kind not in KINDS:
                die(at + f"unknown kind '{kind}' (one of: {', '.join(KINDS)})")
            if "*" in parts[1] or "/..." in parts[1]:
                die(at + f"`{parts[1]}` must name one package")
            if not under(parts[1], feature.root):
                die(at + f"{parts[1]} is not under the root of feature '{feature.name}'")
            if parts[1] in owner:
                die(at + f"{parts[1]} is already a component of feature '{owner[parts[1]]}'")
            owner[parts[1]] = feature.name
            feature.components[parts[1]] = kind
        elif parts[0] == "effect":
            if len(parts) != 2:
                die(at + "expected `effect <import-path>`")
            m.effects.append(parts[1])
        else:
            if len(parts) != 2:
                die(at + "expected `<importer> <imported>`")
            m.edges.append((expand(parts[0]), expand(parts[1])))
    return m


@dataclass
class Feature:
    name: str
    root: str
    components: dict[str, str] = field(default_factory=dict)  # package -> kind


@dataclass
class Map:
    features: list = field(default_factory=list)
    effects: list = field(default_factory=list)
    edges: list = field(default_factory=list)


def expand(pattern: str) -> list[str]:
    if pattern.endswith("/..."):
        stem = pattern[:-4]
        return [stem, stem + ".*"]
    return [pattern]


def is_effect(imp: str, extra: list) -> bool:
    return any(imp == e or imp.startswith(e + ".") for e in (*EFFECTS, *extra))


def overlaps(a: str, b: str) -> bool:
    return a == b or a.startswith(b + ".") or b.startswith(a + ".")


def allowed(src: str, dst: str, edges) -> bool:
    if dst.startswith(src + "."):
        return True
    return any(
        any(fnmatch(src, s) for s in srcs) and any(fnmatch(dst, d) for d in dsts)
        for srcs, dsts in edges
    )


def ports(pkg: Package) -> list[str]:
    """Interfaces declared in a package's non-test files: the Ports it consumes."""
    names = []
    for path in pkg.code:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        names += (JAVA_PORT if path.endswith(".java") else KT_PORT).findall(text)
    return names


def edge_errors(pkgs: dict, roots: list, target: str, m: Map) -> list[str]:
    errors = []
    for name, p in pkgs.items():
        if not under(name, target):
            continue
        for dst in sorted(p.imports):
            internal = any(under(dst, r) for r in roots)
            if internal and not allowed(name, dst, m.edges):
                errors.append(f"import edge not in the map: {name} -> {dst}")
    return errors


def structure_errors(pkgs: dict, m: Map, target: str, strict: bool) -> list[str]:
    errors = []
    kinds = {imp: k for f in m.features for imp, k in f.components.items()}
    touched = [f for f in m.features if overlaps(f.root, target)]
    if not touched:
        return [
            f"{target} is under no feature in the map: add `feature <name> <root>` "
            "and a `component <pkg> <kind>` line for each package with code under it"
        ]
    # Features may share one root: any of them may declare a package under it.
    declared: dict = {}
    for f in m.features:
        declared.setdefault(f.root, set()).update(f.components)
    for f in touched:
        under_root = {name: p for name, p in pkgs.items() if under(name, f.root)}
        built = {name for name, p in under_root.items() if p.code}
        for imp in sorted(built - declared[f.root]):
            errors.append(
                f"{imp} has code under {f.root} but is not a component in "
                "the map; declare it (`component <pkg> <kind>`) or move the code into a declared component"
            )
        if not any(k in EFFECT_FREE for k in f.components.values()):
            errors.append(
                f"feature '{f.name}' declares no core or facade; every feature keeps its decisions "
                "in an effect-free component"
            )
        pending = sorted(imp for imp in f.components if imp not in built)
        # --strict covers the target: one slice, or the whole feature at its root.
        due = [imp for imp in pending if strict and (under(imp, target))]
        if due:
            errors.append(f"feature '{f.name}': declared but not built: {', '.join(imp for imp in due)}")
        later = [imp for imp in pending if imp not in due]
        if later:
            print(f"[seamloop]   feature '{f.name}', not built yet: {', '.join(imp for imp in later)}")
        for imp, kind in sorted(f.components.items()):
            p = under_root.get(imp)
            if kind not in EFFECT_FREE or p is None or not p.code:
                continue
            for dst in sorted(p.imports):
                if is_effect(dst, m.effects):
                    errors.append(
                        f"{imp} is a {kind} but imports the effect {dst}; "
                        "move the effect into an adapter and take it through a Port"
                    )
                elif kinds.get(dst) in ("adapter", "wire"):
                    errors.append(
                        f"{imp} is a {kind} but imports the {kinds[dst]} {dst}; "
                        "a component owns its Ports and the composition root injects the adapters"
                    )
                elif kind == "core" and kinds.get(dst) == "facade":
                    errors.append(
                        f"{imp} is a core but imports the facade {dst}; "
                        "shared types belong in a core"
                    )
            found = ports(p)
            if len(found) > MAX_PORTS:
                errors.append(
                    f"{imp} is a {kind} with {len(found)} Ports ({', '.join(found)}); "
                    f"the cap is {MAX_PORTS}: split it into components"
                )
    return list(dict.fromkeys(errors))


def main() -> int:
    ap = argparse.ArgumentParser(description="Kotlin feature structure and import edges.")
    ap.add_argument("pkg", help="package prefix, e.g. com.acme.checkout")
    ap.add_argument("map", help="the seamloop map")
    ap.add_argument("--strict", action="store_true", help="every declared component under the target must have code")
    args = ap.parse_args()
    if args.pkg.startswith(("./", "/")):
        die("the target is a package prefix such as com.acme.checkout, not a directory")

    pkgs = scan(os.getcwd())
    resolve_imports(pkgs)
    m = load_map(args.map)
    roots = [f.root for f in m.features]

    errors = edge_errors(pkgs, roots, args.pkg, m) + structure_errors(pkgs, m, args.pkg, args.strict)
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
