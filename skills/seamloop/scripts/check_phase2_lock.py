#!/usr/bin/env python3
"""Phase 2 guard: frozen globs, plus a ratchet on tests that passed at --base.

Frozen globs (any change since --base, or in the working tree, fails):
linter configs, cassettes, and every --lock glob. Ports are frozen only when
passed with --lock (give each lock a witness; see SKILL.md).

Ratchet (needs --lang and --target; uses --base): runs the target's tests at
<base> in a temporary git worktree (cached under .git/seamloop/), then in the
working tree. Every test ID that passed at base must still exist and pass, and
no line inside a locked top-level test body may be removed or changed (adding
lines is fine). Red tests and helpers stay free to change.

Red budget: a run may add no more new red tests than it turns green, and at
most --max-new-red (default 5). --strict (before merge) requires zero red.
Without --base every test of the target must pass.

Usage:
    check_phase2_lock.py [--base SHA] [--lock GLOB ...]
                         [--lang go|rust --target PKG_PATH_OR_COMPONENT]
                         [--rename OLD=NEW ...] [--max-new-red N] [--strict]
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


def die(msg: str) -> None:
    print(f"[seamloop] {msg}", file=sys.stderr)
    sys.exit(2)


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
        ["diff", "--name-only"],
        ["diff", "--cached", "--name-only"],
        ["ls-files", "--others", "--exclude-standard"],
    ]
    if base:
        cmds.append(["diff", "--name-only", f"{base}..HEAD"])
    paths: set[str] = set()
    for cmd in cmds:
        for line in git(*cmd, cwd=root).splitlines():
            if line.strip():
                paths.add(line.strip())
    return sorted(paths)


def check_frozen(root: str, base: str | None, extra: list[str]) -> list[str]:
    patterns = FROZEN_PATTERNS + extra
    return [
        p
        for p in changed_files(root, base)
        if any(fnmatch(p, pat) for pat in patterns)
    ]


# --------------------------------------------------------------------------
# Test runs
# --------------------------------------------------------------------------


def run_go(cwd: str, pkg: str, race: bool) -> tuple[dict, dict]:
    cmd = ["go", "test", "-json", "-count=1"]
    if race:
        cmd.append("-race")
    cmd.append(f"{pkg}/...")
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, cwd=cwd)
    status: dict[str, str] = {}
    output: dict[str, list[str]] = {}
    for line in proc.stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        pkg_name = ev.get("Package", "")
        test = ev.get("Test")
        key = f"{pkg_name}::{test}" if test else f"{pkg_name}::<package>"
        action = ev.get("Action")
        if action == "output":
            output.setdefault(key, []).append(ev.get("Output", ""))
        elif action in ("pass", "fail", "skip") and test:
            status[key] = action
        elif action == "fail" and not test and not any(
            k.startswith(f"{pkg_name}::") and k != key for k in status
        ):
            status[key] = "fail"  # build failure: no tests ran
    if proc.stderr.strip() and not status:
        output.setdefault("<go>", []).append(proc.stderr)
        status["<go>::<build>"] = "fail"
    return status, output


RUST_RUNNING = re.compile(r"^\s*Running (?:unittests )?(\S+)")
RUST_TEST = re.compile(r"^test (\S+) \.\.\. (ok|FAILED|ignored)")


def run_rust(cwd: str, component: str, target_dir: str | None) -> tuple[dict, dict]:
    env = dict(os.environ)
    if target_dir:
        env["CARGO_TARGET_DIR"] = target_dir
    proc = subprocess.run(
        ["cargo", "test", "--no-fail-fast"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, check=False, cwd=cwd, env=env,
    )
    status: dict[str, str] = {}
    binary = ""
    for line in proc.stdout.splitlines():
        m = RUST_RUNNING.match(line)
        if m:
            binary = m.group(1)
            continue
        m = RUST_TEST.match(line)
        if not m:
            continue
        name, result = m.groups()
        in_target = (
            name.startswith(f"{component}::")
            or f"::{component}::" in name
            or f"{component}_integration" in binary
        )
        if in_target:
            status[f"{binary}::{name}"] = {"ok": "pass", "FAILED": "fail"}.get(
                result, "skip"
            )
    output = {"<cargo>": [proc.stdout[-4000:]]} if proc.returncode else {}
    if proc.returncode and not status:
        status["<cargo>::<build>"] = "fail"
    return status, output


# --------------------------------------------------------------------------
# Test bodies
# --------------------------------------------------------------------------


def walk(root: str, suffix: str):
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in (".git", "target", "vendor", "node_modules")]
        for f in files:
            if f.endswith(suffix):
                yield os.path.join(d, f)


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


def go_dirs(root: str, target: str) -> dict[str, str]:
    proc = subprocess.run(
        ["go", "list", "-f", "{{.ImportPath}} {{.Dir}}", f"{target}/..."],
        capture_output=True, text=True, check=False, cwd=root,
    )
    dirs = {}
    for line in proc.stdout.splitlines():
        imp, _, d = line.partition(" ")
        dirs[imp] = d
        dirs[imp + "_test"] = d  # external test package
    return dirs


def go_body(pkg_dir: str, test: str) -> list[str] | None:
    sig = re.compile(rf"^()func {re.escape(test)}\(")
    found = []
    for name in sorted(os.listdir(pkg_dir)):
        if name.endswith("_test.go"):
            found += extract(os.path.join(pkg_dir, name), sig)
    return found[0] if len(found) == 1 else None


def rust_body(root: str, name: str) -> list[str] | None:
    fn = name.split("::")[-1]
    sig = re.compile(
        rf"^(\s*)(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn {re.escape(fn)}\s*[(<]"
    )
    found = []
    for path in walk(root, ".rs"):
        found += extract(path, sig)
    return found[0] if len(found) == 1 else None


def bodies_for(root: str, lang: str, target: str, passed: list[str]) -> dict:
    bodies: dict[str, list[str]] = {}
    dirs = go_dirs(root, target) if lang == "go" else {}
    for tid in passed:
        pkg, _, test = tid.partition("::")
        if lang == "go":
            if "/" in test or test.startswith("<"):
                continue  # subtests are locked by ID; the parent holds the body
            if pkg not in dirs:
                continue
            body = go_body(dirs[pkg], test)
        else:
            body = rust_body(root, test)
        if body is not None:
            bodies[tid] = body
    return bodies


def subsequence_gap(base: list[str], cur: list[str]) -> str | None:
    """Return the first base line missing (in order) from cur, else None."""
    i = 0
    for line in base:
        while i < len(cur) and cur[i] != line:
            i += 1
        if i == len(cur):
            return line
        i += 1
    return None


# --------------------------------------------------------------------------
# Ratchet
# --------------------------------------------------------------------------


def run_tests(lang: str, cwd: str, target: str, race: bool, cache_root: str):
    if lang == "go":
        return run_go(cwd, target, race)
    return run_rust(cwd, target, os.path.join(cache_root, "cargo-target"))


def base_snapshot(root: str, prefix: str, base: str, lang: str, target: str) -> dict:
    sha = git("rev-parse", f"{base}^{{commit}}", cwd=root).strip()
    common = git("rev-parse", "--git-common-dir", cwd=root).strip()
    cache_root = os.path.join(root, common) if not os.path.isabs(common) else common
    cache_root = os.path.join(cache_root, "seamloop")
    os.makedirs(cache_root, exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", target)
    cache = os.path.join(cache_root, f"{sha}-{lang}-{slug}.json")
    if os.path.exists(cache):
        with open(cache, encoding="utf-8") as fh:
            return json.load(fh)

    print(f"[seamloop]   running tests at base {sha[:12]} in a temporary worktree...")
    wt = tempfile.mkdtemp(prefix="seamloop-base-")
    try:
        git("worktree", "add", "--detach", "--force", wt, sha, cwd=root)
        cwd = os.path.join(wt, prefix)
        status, _ = run_tests(lang, cwd, target, False, cache_root)
        passed = [t for t, s in status.items() if s == "pass"]
        snap = {
            "sha": sha,
            "status": status,
            "bodies": bodies_for(cwd, lang, target, passed),
        }
    finally:
        subprocess.run(
            ["git", "worktree", "remove", "--force", wt],
            capture_output=True, check=False, cwd=root,
        )
        shutil.rmtree(wt, ignore_errors=True)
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


def ratchet(args, root: str, prefix: str) -> list[str]:
    cwd = os.path.join(root, prefix)
    cache_root = os.path.join(root, git("rev-parse", "--git-common-dir", cwd=root).strip(), "seamloop")
    errors: list[str] = []
    print("[seamloop]   running tests in the working tree...")
    cur, out = run_tests(args.lang, cwd, args.target, args.lang == "go", cache_root)

    red_now = leaves(t for t, s in cur.items() if s == "fail")

    if not args.base:
        if red_now:
            errors.append(f"{len(red_now)} red test(s) and no --base: every test must pass")
    else:
        snap = base_snapshot(root, prefix, args.base, args.lang, args.target)
        base = snap["status"]
        locked = [t for t, s in base.items() if s == "pass"]
        for tid in sorted(locked):
            if tid not in cur:
                errors.append(f"locked test missing (deleted or renamed): {tid}")
            elif cur[tid] != "pass":
                errors.append(f"locked test no longer passes ({cur[tid]}): {tid}")

        renames = [tuple(r.split("=", 1)) for r in args.rename]
        cur_bodies = bodies_for(cwd, args.lang, args.target, list(snap["bodies"]))
        for tid, body in snap["bodies"].items():
            now = cur_bodies.get(tid)
            if now is None:
                continue  # reported above if the test itself went missing
            gap = subsequence_gap(apply_renames(body, renames), now)
            if gap is not None:
                errors.append(f"locked test body changed: {tid}\n      removed/changed line: {gap.strip()}")

        base_red = {t for t, s in base.items() if s == "fail"}
        new_red = red_now - set(base)
        turned_green = leaves(t for t in base_red if cur.get(t) == "pass")
        print(
            f"[seamloop]   locked={len(locked)} red_now={len(red_now)} "
            f"new_red={len(new_red)} turned_green={len(turned_green)}"
        )
        if new_red and (len(new_red) > len(turned_green) or len(new_red) > args.max_new_red):
            errors.append(
                f"red budget exceeded: {len(new_red)} new red vs {len(turned_green)} "
                f"turned green (cap {args.max_new_red}): {', '.join(sorted(new_red))}"
            )
        if args.strict and red_now:
            errors.append(f"--strict: {len(red_now)} red test(s); nothing merged is red")

    for tid in sorted(red_now)[:10]:
        print(f"[seamloop]   RED {tid}")
        tail = "".join(out.get(tid, []))[-1500:].rstrip()
        if tail:
            print("      " + tail.replace("\n", "\n      "))
    for key in ("<go>", "<cargo>"):
        if key in out and (cur.get(f"{key}::<build>") == "fail"):
            print("".join(out[key])[-3000:])
    return errors


# --------------------------------------------------------------------------


def main() -> int:
    ap = argparse.ArgumentParser(description="Phase 2 frozen globs + test ratchet.")
    ap.add_argument("--base", help="Lock commit SHA; check commits base..HEAD and ratchet against it.")
    ap.add_argument("--lock", action="append", default=[], help="Extra frozen glob (repeatable). Name its witness.")
    ap.add_argument("--lang", choices=["go", "rust"], help="Enables the test ratchet.")
    ap.add_argument("--target", help="Go package path (./internal/x) or Rust component name.")
    ap.add_argument("--rename", action="append", default=[], metavar="OLD=NEW",
                    help="Identifier renamed in this run; applied to locked bodies before comparing.")
    ap.add_argument("--max-new-red", type=int, default=5)
    ap.add_argument("--strict", action="store_true", help="Pre-merge: zero red tests.")
    args = ap.parse_args()
    if bool(args.lang) != bool(args.target):
        die("--lang and --target go together")
    if any("=" not in r for r in args.rename):
        die("--rename takes OLD=NEW")

    root = git("rev-parse", "--show-toplevel").strip()
    prefix = git("rev-parse", "--show-prefix").strip()

    errors = [f"frozen file changed: {p}" for p in check_frozen(root, args.base, args.lock)]
    if args.lang:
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
