#!/usr/bin/env python3
"""Phase 2 guard: frozen globs, plus a ratchet on tests that passed at --base.

Frozen globs (any change since --base, or in the working tree, fails; a move
counts as a change): linter configs, cassettes, the --edges map, and every
--lock glob. Ports are frozen only when
passed with --lock (give each lock a witness; see SKILL.md).

Ratchet (uses --base): runs the target's tests at <base> in a temporary git
worktree (cached under .git/seamloop/), then in the working tree, with the same
flags. Every test ID that passed at base must still exist and pass, and no line
inside a locked top-level test body may be removed or changed. Lines may be
added, except early exits or disabling wrappers (`return`, `if false`, block
comments, `goto`), which are rejected as a heuristic guard.

Red budget: a run may add no more new red tests than it turns green, and at
most --max-new-red (default 5). --strict (before merge) requires zero red, and
every test that was red at base must still exist and pass: those are the
slice's skeleton cases. Their bodies may change, but a removed or changed line
is printed for review.

The base must compile and run all its tests; otherwise the ratchet would lock
nothing, so the check fails.
Without --base every test of the target must pass. A target with no tests
fails.

Usage:
    check_phase2_lock.py --lang go|rust --target PKG_PATH_OR_COMPONENT
                         [--base SHA] [--lock GLOB ...] [--rename OLD=NEW ...]
                         [--max-new-red N] [--strict]
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from fnmatch import fnmatch

FROZEN_PATTERNS = [
    "**/clippy.toml",
    "clippy.toml",
    "**/.golangci.*",
    ".golangci.*",
    "**/cassettes/**",
    "cassettes/**",
]

# Bump when the snapshot format or test flags change, so old caches are ignored.
SNAPSHOT_VERSION = "4"

# Inserted lines inside a locked body that can neutralize it while every
# original line survives. Heuristic, not a proof.
NEUTRALIZERS = re.compile(r"\breturn\b|\bgoto\b|/\*|\*/|^\s*if\s+(?:false|true|!true)\b")


def die(msg: str) -> None:
    print(f"[seamloop] {msg}", file=sys.stderr)
    sys.exit(2)


def warn(msg: str) -> None:
    print(f"[seamloop]   WARNING: {msg}")


def git(*args: str, cwd: str | None = None) -> str:
    proc = subprocess.run(
        ["git", *args], capture_output=True, text=True, check=False, cwd=cwd
    )
    if proc.returncode != 0:
        die(f"git error: {proc.stderr.strip()}")
    return proc.stdout


# --------------------------------------------------------------------------
# Frozen globs
# --------------------------------------------------------------------------


def changed_files(root: str, base: str | None) -> list[str]:
    """Committed (since base), staged, unstaged and untracked paths."""
    cmds = [
        # --no-renames: a frozen file moved away must show up under its old path.
        ["diff", "--no-renames", "--name-only"],
        ["diff", "--no-renames", "--cached", "--name-only"],
        ["ls-files", "--others", "--exclude-standard"],
    ]
    if base:
        cmds.append(["diff", "--no-renames", "--name-only", f"{base}..HEAD"])
    paths: set[str] = set()
    for cmd in cmds:
        for line in git(*cmd, cwd=root).splitlines():
            if line.strip():
                paths.add(line.strip())
    return sorted(paths)


def check_frozen(changed: list[str], extra: list[str]) -> list[str]:
    patterns = FROZEN_PATTERNS + extra
    return [p for p in changed if any(fnmatch(p, pat) for pat in patterns)]


def map_paths(root: str, edges: str) -> set[str]:
    """Root-relative paths of the map, however --edges spells it (./x, absolute,
    from a subdirectory). A symlinked map counts as both the link and its target."""
    top = os.path.realpath(root)
    link = os.path.join(os.path.realpath(os.path.dirname(edges) or "."), os.path.basename(edges))
    return {os.path.relpath(p, top) for p in (link, os.path.realpath(edges))}


def is_tracked(root: str, path: str) -> bool:
    return subprocess.run(
        ["git", "ls-files", "--error-unmatch", "--", f":(literal){path}"],
        capture_output=True, check=False, cwd=root,
    ).returncode == 0


# --------------------------------------------------------------------------
# Test runs
#
# Each runner returns a Run: status {test_id: pass|fail|skip}, per-test output,
# the set of packages/crates that failed to compile, and an env_error string
# when the toolchain failed before any test or compile result was reported.
# --------------------------------------------------------------------------


class Run:
    def __init__(self) -> None:
        self.status: dict[str, str] = {}
        self.output: dict[str, list[str]] = {}
        self.build_failed: dict[str, str] = {}  # package/crate -> output tail
        self.pkg_fail: set[str] = set()  # packages that failed with no failing test: crashed harness
        self.env_error: str = ""


GO_FLAGS = ["-race"]


def run_go(cwd: str, pkg: str) -> Run:
    proc = subprocess.run(
        ["go", "test", "-json", "-count=1", *GO_FLAGS, f"{pkg}/..."],
        capture_output=True, text=True, check=False, cwd=cwd,
    )
    run = Run()
    seen_pkgs: set[str] = set()
    pkg_fail: set[str] = set()
    build_out: dict[str, list[str]] = {}
    events = 0
    for line in proc.stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        events += 1
        action = ev.get("Action")
        if action in ("build-output", "build-fail"):
            ip = ev.get("ImportPath", "")
            build_out.setdefault(ip, []).append(ev.get("Output", ""))
            continue
        pkg_name = ev.get("Package", "")
        test = ev.get("Test")
        if not test:
            if action == "output":
                build_out.setdefault(pkg_name, []).append(ev.get("Output", ""))
            elif action == "fail":
                pkg_fail.add(pkg_name)
            continue
        seen_pkgs.add(pkg_name)
        key = f"{pkg_name}::{test}"
        if action == "output":
            run.output.setdefault(key, []).append(ev.get("Output", ""))
        elif action in ("pass", "fail", "skip"):
            run.status[key] = action
    no_compile = pkg_fail - seen_pkgs
    for p in no_compile:
        # Package failed with no test events: it did not compile (or TestMain died).
        tail = "".join(build_out.get(p, []) + build_out.get(f"{p} [{p}.test]", []))
        # Before Go 1.24 compiler errors are on stderr, not in the JSON stream.
        run.build_failed[p] = (proc.stderr[-2500:] + tail)[-3000:]
    # An ordinary red test also fails its package; only an unexplained failure is a crash.
    red_pkgs = {k.split("::", 1)[0] for k, s in run.status.items() if s == "fail"}
    run.pkg_fail = (pkg_fail & seen_pkgs) - red_pkgs
    explained = no_compile or run.pkg_fail or any(s == "fail" for s in run.status.values())
    if proc.returncode != 0 and not explained:
        run.env_error = (
            "go test exited nonzero but reported no failing test or package "
            "(crashed harness?):\n" + (proc.stderr or proc.stdout)[-2000:]
        )
    return run


RUST_RUNNING = re.compile(r"^\s*Running (?:unittests )?(\S+)(?: \(([^)]+)\))?")
RUST_TEST = re.compile(r"^test (\S+)(?: - should panic)? \.\.\. (ok|FAILED|ignored)")
RUST_COMPILE_FAIL = re.compile(r"error: could not compile `([^`]+)`")


def rust_in_target(component: str, src: str, name: str) -> bool:
    if os.path.basename(src) == f"{component}_integration.rs":
        return True
    return name.startswith(f"{component}::") or f"::{component}::" in name


def run_rust(cwd: str, component: str, target_dir: str) -> Run:
    env = dict(os.environ, CARGO_TARGET_DIR=target_dir)
    proc = subprocess.run(
        ["cargo", "test", "--no-fail-fast"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, check=False, cwd=cwd, env=env,
    )
    run = Run()
    src, crate = "", ""
    tests_seen = 0
    for line in proc.stdout.splitlines():
        m = RUST_RUNNING.match(line)
        if m:
            src = m.group(1)
            deps = m.group(2) or ""
            crate = re.sub(r"-[0-9a-f]{8,}$", "", os.path.basename(deps)) or "?"
            continue
        m = RUST_TEST.match(line)
        if not m:
            continue
        tests_seen += 1
        name, result = m.groups()
        if rust_in_target(component, src, name):
            run.status[f"{crate}:{src}::{name}"] = {"ok": "pass", "FAILED": "fail"}.get(
                result, "skip"
            )
    for crate_name in RUST_COMPILE_FAIL.findall(proc.stdout):
        run.build_failed[crate_name] = proc.stdout[-3000:]
    failing = any(s == "fail" for s in run.status.values())
    if proc.returncode != 0 and not failing and not run.build_failed:
        run.env_error = (
            "cargo test exited nonzero but reported no failing test:\n" + proc.stdout[-2000:]
        )
    if proc.returncode != 0:
        run.output["<cargo>"] = [proc.stdout[-3000:]]
    return run


# --------------------------------------------------------------------------
# Test bodies
# --------------------------------------------------------------------------


def extract(path: str, sig: re.Pattern) -> list[list[str]]:
    with open(path, encoding="utf-8", errors="replace") as fh:
        lines = fh.read().splitlines()
    bodies = []
    for i, line in enumerate(lines):
        m = sig.match(line)
        if not m:
            continue
        close = m.group(1) + "}"
        for j in range(i + 1, len(lines)):
            if lines[j] == close:
                bodies.append([x.rstrip() for x in lines[i : j + 1]])
                break
    return bodies


def go_test_files(root: str, target: str) -> dict[str, list[str]]:
    """Import path -> test files go would compile (build tags respected)."""
    fmt = "{{.ImportPath}}\t{{.Dir}}\t{{join .TestGoFiles \",\"}}\t{{join .XTestGoFiles \",\"}}"
    proc = subprocess.run(
        ["go", "list", *GO_FLAGS, "-f", fmt, f"{target}/..."],
        capture_output=True, text=True, check=False, cwd=root,
    )
    files: dict[str, list[str]] = {}
    for line in proc.stdout.splitlines():
        imp, d, t, x = (line.split("\t") + ["", "", ""])[:4]
        files[imp] = [os.path.join(d, f) for f in (t.split(",") + x.split(",")) if f]
    return files


GO_TEST_FUNC = re.compile(r"^func ((?:Test|Fuzz)(?![a-z])\w*)\(\w+ \*testing\.[TF]\)", re.M)


def go_not_run(root: str, target: str, run: Run) -> list[str]:
    """Tests a failed package declares but never reported: a panic or os.Exit in
    one Go test stops every test after it."""
    failed = {k.split("::", 1)[0] for k, s in run.status.items() if s == "fail"} | run.pkg_fail
    missing = []
    for pkg, files in go_test_files(root, target).items():
        if pkg not in failed:
            continue
        for path in files:
            with open(path, encoding="utf-8", errors="replace") as fh:
                names = GO_TEST_FUNC.findall(fh.read())
            missing += [f"{pkg}::{n}" for n in names if f"{pkg}::{n}" not in run.status]
    return sorted(missing)


def go_body(files: list[str], test: str) -> list[str] | None:
    sig = re.compile(rf"^()func {re.escape(test)}\(")
    found = [b for f in files for b in extract(f, sig)]
    return found[0] if len(found) == 1 else None


def rust_crate_dirs(root: str) -> dict[str, str]:
    """Compiled target name (as in target/debug/deps) -> package directory."""
    proc = subprocess.run(
        ["cargo", "metadata", "--no-deps", "--format-version", "1"],
        capture_output=True, text=True, check=False, cwd=root,
    )
    dirs: dict[str, str] = {}
    try:
        meta = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return dirs
    for pkg in meta.get("packages", []):
        pdir = os.path.dirname(pkg["manifest_path"])
        for tgt in pkg.get("targets", []):
            dirs[tgt["name"].replace("-", "_")] = pdir
    return dirs


def rust_candidates(root: str, src: str) -> list[str]:
    out = []
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in (".git", "target", "vendor", "node_modules")]
        out += [os.path.join(d, f) for f in files if f.endswith(".rs")]
    if src.startswith("tests/") or "/tests/" in src:
        stem = os.path.splitext(os.path.basename(src))[0]
        out = [p for p in out if os.path.basename(p) == f"{stem}.rs" or f"/tests/{stem}/" in p]
    return out


def rust_body(root: str, tid: str, crate_dirs: dict[str, str]) -> list[str] | None:
    head, _, name = tid.partition("::")
    crate, _, src = head.partition(":")
    root = crate_dirs.get(crate, root)
    parts = name.split("::")
    fn, modules = parts[-1], [m for m in parts[:-1] if m != "tests"]
    sig = re.compile(
        rf"^(\s*)(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn {re.escape(fn)}\s*[(<]"
    )
    found = []
    for path in rust_candidates(root, src):
        for body in extract(path, sig):
            found.append((path, body))
    if len(found) > 1 and modules:
        # Narrow by module path: src/<m>/..., src/<m>.rs
        found = [
            (p, b) for p, b in found
            if all(f"/{m}/" in p or p.endswith(f"/{m}.rs") for m in modules)
        ] or found
    return found[0][1] if len(found) == 1 else None


def bodies_for(root: str, lang: str, target: str, ids: list[str]) -> tuple[dict, list[str]]:
    """Return ({test_id: body}, [ids whose body could not be resolved])."""
    bodies: dict[str, list[str]] = {}
    unresolved: list[str] = []
    files = go_test_files(root, target) if lang == "go" else {}
    crate_dirs = rust_crate_dirs(root) if lang == "rust" else {}
    for tid in ids:
        pkg, _, test = tid.partition("::")
        if lang == "go":
            if "/" in test:
                continue  # subtests are locked by ID; the parent holds the body
            body = go_body(files.get(pkg, []), test)
        else:
            body = rust_body(root, tid, crate_dirs)
        if body is None:
            unresolved.append(tid)
        else:
            bodies[tid] = body
    return bodies, unresolved


def body_violation(base: list[str], cur: list[str]) -> str | None:
    """Base lines must survive in order; inserted lines may not neutralize."""
    matched: list[int] = []
    i = 0
    for line in base:
        while i < len(cur) and cur[i] != line:
            i += 1
        if i == len(cur):
            return f"removed/changed line: {line.strip()}"
        matched.append(i)
        i += 1
    keep = set(matched)
    for k in range(matched[0], matched[-1]):
        if k not in keep and NEUTRALIZERS.search(cur[k]):
            return f"inserted line can disable the test: {cur[k].strip()}"
    return None


# --------------------------------------------------------------------------
# Ratchet
# --------------------------------------------------------------------------


def run_tests(lang: str, cwd: str, target: str, cargo_target: str) -> Run:
    if lang == "go":
        return run_go(cwd, target)
    return run_rust(cwd, target, cargo_target)


def work_cargo_target(root: str) -> str:
    """Cargo target dir of this checkout only.

    Cargo decides freshness by mtime, so two source trees sharing a target dir can
    run each other's binaries. --git-dir (not --git-common-dir) is per worktree.
    """
    git_dir = git("rev-parse", "--git-dir", cwd=root).strip()
    return os.path.join(root, git_dir, "seamloop", "cargo-target-work")


def cache_dir(root: str) -> str:
    common = git("rev-parse", "--git-common-dir", cwd=root).strip()
    path = os.path.join(root, common, "seamloop")
    os.makedirs(path, exist_ok=True)
    return path


def base_snapshot(root: str, prefix: str, base: str, lang: str, target: str) -> dict:
    sha = git("rev-parse", f"{base}^{{commit}}", cwd=root).strip()
    cache_root = cache_dir(root)
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", target)
    cache = os.path.join(cache_root, f"v{SNAPSHOT_VERSION}-{sha}-{lang}-{slug}.json")
    if os.path.exists(cache):
        with open(cache, encoding="utf-8") as fh:
            return json.load(fh)

    print(f"[seamloop]   running tests at base {sha[:12]} in a temporary worktree...")
    tmp = tempfile.mkdtemp(prefix="seamloop-base-")
    wt = os.path.join(tmp, "tree")
    try:
        git("worktree", "add", "--detach", "--force", wt, sha, cwd=root)
        cwd = os.path.join(wt, prefix)
        run = run_tests(lang, cwd, target, os.path.join(tmp, "cargo-target"))
        if run.env_error:
            die(
                f"base run at {sha[:12]} failed before any test ran; refusing to "
                f"cache an empty ratchet. Fix the environment and retry:\n{run.env_error}"
            )
        passed = [t for t, s in run.status.items() if s == "pass"]
        red = [t for t, s in run.status.items() if s == "fail"]
        bodies, unresolved = bodies_for(cwd, lang, target, passed)
        red_bodies, _ = bodies_for(cwd, lang, target, red)
        snap = {
            "sha": sha,
            "status": run.status,
            "bodies": bodies,
            "red_bodies": red_bodies,
            "unresolved": unresolved,
            "build_failed": run.build_failed,
            "not_run": go_not_run(cwd, target, run) if lang == "go" else [],
        }
    finally:
        subprocess.run(
            ["git", "worktree", "remove", "--force", wt],
            capture_output=True, check=False, cwd=root,
        )
        shutil.rmtree(tmp, ignore_errors=True)
    if not snap["build_failed"] and not snap["not_run"]:  # a failure may be environmental: rerun next time
        with open(cache, "w", encoding="utf-8") as fh:
            json.dump(snap, fh)
    return snap


def leaves(ids) -> set[str]:
    ids = set(ids)
    return {t for t in ids if not any(o != t and o.startswith(t + "/") for o in ids)}


def apply_renames(lines: list[str], renames: list[tuple[str, str]]) -> list[str]:
    out = []
    for line in lines:
        for old, new in renames:
            line = re.sub(rf"\b{re.escape(old)}\b", new, line)
        out.append(line)
    return out


def owner(tid: str, lang: str) -> str:
    """Package (Go) or crate (Rust) a test ID belongs to."""
    head = tid.split("::", 1)[0]
    return head if lang == "go" else head.split(":", 1)[0]


def ratchet(args, root: str, prefix: str) -> list[str]:
    cwd = os.path.join(root, prefix)
    errors: list[str] = []
    print("[seamloop]   running tests in the working tree...")
    run = run_tests(args.lang, cwd, args.target, work_cargo_target(root))
    if run.env_error:
        die(f"test run failed before any test ran:\n{run.env_error}")
    cur = run.status

    for name, tail in run.build_failed.items():
        errors.append(f"does not compile: {name}\n      " + tail.strip().replace("\n", "\n      ")[-2500:])
    broken = set(run.build_failed)
    for name in sorted(run.pkg_fail):
        errors.append(f"package failed without a failing test (harness or TestMain exit): {name}")
        broken.add(name)

    red_now = leaves(t for t, s in cur.items() if s == "fail")
    if not cur and not broken:
        errors.append(f"no tests matched target '{args.target}' (typo, or no tests yet?)")

    if not args.base:
        if red_now:
            errors.append(f"{len(red_now)} red test(s) and no --base: every test must pass")
    else:
        snap = base_snapshot(root, prefix, args.base, args.lang, args.target)
        base = snap["status"]
        for name, tail in snap["build_failed"].items():
            errors.append(
                f"the base does not compile, so its tests cannot be ratcheted: {name}\n"
                "      Commit stubs so the skeleton tests compile and fail, then run\n"
                "      `verify_component.sh start`. If it needs generated or ignored files, make them part of the commit.\n      "
                + tail.strip().replace("\n", "\n      ")[-1500:]
            )
        if snap["not_run"]:
            errors.append(
                "a panic or exit at the base stopped these tests from running, so they cannot be "
                f"ratcheted: {', '.join(snap['not_run'])}\n"
                "      Make the stubs return zero values instead of panicking, commit, and run `verify_component.sh start`."
            )
        base_ok = not snap["build_failed"] and not snap["not_run"]
        if snap.get("unresolved"):
            warn(
                "locked by ID only; body not resolved (duplicate or unusual signature): "
                + ", ".join(snap["unresolved"])
            )
        locked = [t for t, s in base.items() if s == "pass"]
        for tid in sorted(locked):
            if owner(tid, args.lang) in broken:
                continue  # reported once as a compile failure
            if tid not in cur:
                errors.append(f"locked test missing (deleted or renamed): {tid}")
            elif cur[tid] != "pass":
                errors.append(f"locked test no longer passes ({cur[tid]}): {tid}")

        renames = [tuple(r.split("=", 1)) for r in args.rename]
        for old, new in renames:
            print(f"[seamloop]   rename: {old} -> {new} (locked test bodies rewritten)")
        cur_bodies, _ = bodies_for(cwd, args.lang, args.target, list(snap["bodies"]))
        for tid, body in snap["bodies"].items():
            now = cur_bodies.get(tid)
            if now is None:
                if tid in cur:
                    errors.append(f"locked test body not found (moved or duplicated?): {tid}")
                continue  # otherwise reported above as missing
            problem = body_violation(apply_renames(body, renames), now)
            if problem:
                errors.append(f"locked test body changed: {tid}\n      {problem}")

        base_red = {t for t, s in base.items() if s == "fail"}
        unmet = sorted(
            t for t in base_red if cur.get(t) != "pass" and owner(t, args.lang) not in broken
        )
        if args.strict:
            errors += [
                f"--strict: test red at base must exist and pass ({cur.get(t, 'missing')}): {t}"
                for t in unmet
            ]
        else:
            gone = [t for t in unmet if t not in cur]
            if gone:
                warn(f"red at base and now missing; --strict will fail: {', '.join(gone)}")
        now_red_bodies, _ = bodies_for(cwd, args.lang, args.target, list(snap["red_bodies"]))
        for tid, body in snap["red_bodies"].items():
            now = now_red_bodies.get(tid)
            problem = body_violation(apply_renames(body, renames), now) if now else None
            if problem:
                warn(f"red-at-base test was rewritten, review it: {tid}\n      {problem}")
        new_red = red_now - base_red
        turned_green = leaves(t for t in base_red if cur.get(t) == "pass")
        print(
            f"[seamloop]   locked={len(locked)} red_now={len(red_now)} "
            f"new_red={len(new_red)} turned_green={len(turned_green)}"
        )
        # Without a usable base every red looks new; that error is already reported.
        if base_ok and new_red and (len(new_red) > len(turned_green) or len(new_red) > args.max_new_red):
            errors.append(
                f"red budget exceeded: {len(new_red)} new red vs {len(turned_green)} "
                f"turned green (cap {args.max_new_red}): {', '.join(sorted(new_red))}"
            )
    if args.strict and (red_now or broken):
        errors.append(f"--strict: {len(red_now)} red test(s), {len(broken)} broken; nothing merged is red")
    if args.strict and not broken and not any(s == "pass" for s in cur.values()):
        errors.append("--strict: no passing test was executed for this target (skipped-only or empty)")

    for tid in sorted(red_now)[:10]:
        print(f"[seamloop]   RED {tid}")
        tail = "".join(run.output.get(tid, []))[-1500:].rstrip()
        if tail:
            print("      " + tail.replace("\n", "\n      "))
    return errors


# --------------------------------------------------------------------------


def main() -> int:
    ap = argparse.ArgumentParser(description="Phase 2 frozen globs + test ratchet.")
    ap.add_argument("--lang", choices=["go", "rust"], required=True)
    ap.add_argument("--target", required=True, help="Go package path (./internal/x) or Rust component name.")
    ap.add_argument("--edges", help="the map file; frozen on every run — only a human edits it.")
    ap.add_argument("--base", help="Slice lock SHA; check commits base..HEAD and ratchet against it.")
    ap.add_argument("--lock", action="append", default=[], help="Extra frozen glob (repeatable). Name its witness.")
    ap.add_argument("--rename", action="append", default=[], metavar="OLD=NEW",
                    help="Identifier renamed in this run; applied to locked bodies before comparing.")
    ap.add_argument("--max-new-red", type=int, default=5)
    ap.add_argument("--strict", action="store_true", help="Pre-merge: zero red tests.")
    args = ap.parse_args()
    if any("=" not in r for r in args.rename):
        die("--rename takes OLD=NEW")
    ident = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
    for r in args.rename:
        old, new = r.split("=", 1)
        if not (ident.match(old) and ident.match(new)):
            die(f"--rename takes identifiers as OLD=NEW, got: {r}")

    root = git("rev-parse", "--show-toplevel").strip()
    prefix = git("rev-parse", "--show-prefix").strip()

    changed = changed_files(root, args.base)
    maps = map_paths(root, args.edges) if args.edges else set()
    errors = []
    if maps & set(changed):
        errors.append(
            f"the map changed ({args.edges}): only a human edits the map — commit the "
            "approved map, then run `verify_component.sh start` for the next slice"
        )
    for p in sorted(maps - set(changed)):
        if not is_tracked(root, p):
            warn(f"the map is not tracked in this repo, so changes to it cannot be detected: {p}")
    errors += [f"frozen file changed: {p}" for p in check_frozen(changed, args.lock) if p not in maps]
    errors += ratchet(args, root, prefix)

    if errors:
        print("[seamloop] PHASE 2 LOCK VIOLATION:")
        for e in errors:
            print(f"  - {e}")
        print("\nFix the code, not the locked test. If a witnessed lock must change, "
              "STOP and emit a Seam Escalation.")
        return 1

    scope = f"{args.base}..HEAD + working tree" if args.base else "working tree only"
    print(f"[seamloop] Phase 2 lock check passed ({scope}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
