"""Regression suite for the seamloop gate: runs verify_component.sh on throwaway repos.

    python3 -m unittest discover -s tests -v

SEAMLOOP_SCRIPTS=<dir> points the suite at another copy of the scripts.
"""

import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS = Path(
    os.environ.get("SEAMLOOP_SCRIPTS")
    or Path(__file__).resolve().parent.parent / "skills/seamloop/scripts"
).resolve()

# The caller's git and cargo settings must not leak into the fixtures.
ENV = {
    k: v for k, v in os.environ.items()
    if not k.startswith("GIT_") and k not in ("CARGO_TERM_COLOR", "CARGO_TARGET_DIR", "GOFLAGS")
}
ENV.update(
    GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GOWORK="off",
    GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
    GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com",
)


def needs(tool: str):
    """Skip without the toolchain, except in CI, where a skip would hide a break."""
    missing = not shutil.which(tool) and not os.environ.get("SEAMLOOP_REQUIRE_TOOLS")
    return unittest.skipIf(missing, f"{tool} not installed")


class GateCase(unittest.TestCase):
    repo_name = "repo"
    lang = ""
    target = ""
    files: dict[str, str] = {}

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="seamloop-test-")
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve() / self.repo_name
        self.repo.mkdir()
        self.git("init", "-q")
        for path, text in self.files.items():
            self.write(path, text)
        self.base = self.commit()

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=self.repo, env=ENV, check=True, capture_output=True, text=True
        ).stdout.strip()

    def commit(self) -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "x")
        return self.git("rev-parse", "HEAD")

    def write(self, path: str, text: str) -> None:
        p = self.repo / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def replace(self, path: str, old: str, new: str) -> None:
        text = (self.repo / path).read_text()
        self.assertIn(old, text)
        self.write(path, text.replace(old, new))

    def gate(self, *opts: str, cwd: Path | None = None) -> tuple[int, str]:
        proc = subprocess.run(
            [str(SCRIPTS / "verify_component.sh"), self.lang, self.target, "--base", self.base, *opts],
            cwd=cwd or self.repo, env=ENV, capture_output=True, text=True, check=False,
        )
        return proc.returncode, proc.stdout + proc.stderr

    def assertPasses(self, *opts: str, **kw) -> str:
        code, out = self.gate(*opts, **kw)
        self.assertEqual(code, 0, out)
        return out

    def assertFails(self, expected: str, *opts: str, **kw) -> str:
        code, out = self.gate(*opts, **kw)
        self.assertEqual(code, 1, out)
        self.assertIn(expected, out)
        return out


CART_TEST = """package cart

import "testing"

func TestAdd(t *testing.T) {
	if Add(1, 2) != 3 {
		t.Fatal("wrong sum")
	}
}
"""


def go_test(name: str, want: int) -> str:
    return (
        f'package cart\n\nimport "testing"\n\nfunc {name}(t *testing.T) {{\n'
        f'\tif Add(1, 1) != {want} {{\n\t\tt.Fatal("red")\n\t}}\n}}\n'
    )


@needs("go")
class GoGate(GateCase):
    lang = "go"
    target = "./internal/co"
    files = {
        "go.mod": "module example.com/m\n\ngo 1.21\n",
        "internal/co/cart/cart.go": "package cart\n\nfunc Add(a, b int) int { return a + b }\n",
        "internal/co/cart/cart_test.go": CART_TEST,
        "internal/co/cassettes/x.json": '{"a": 1}\n',
        "map": "feature co ./internal/co\ncomponent ./internal/co/cart core\n",
    }

    def test_clean_tree_passes(self):
        self.assertPasses("--edges", "map", "--strict")

    # Red budget ---------------------------------------------------------

    def test_red_at_base_may_stay_red(self):
        self.write("internal/co/cart/red_test.go", go_test("TestRed", 9))
        self.base = self.commit()
        self.assertPasses("--edges", "map")
        self.assertFails("--strict: 1 red test(s)", "--edges", "map", "--strict")

    def test_new_red_paired_with_turned_green_passes(self):
        self.write("internal/co/cart/red_test.go", go_test("TestRed", 9))
        self.base = self.commit()
        self.write("internal/co/cart/red_test.go", go_test("TestRed", 2))
        self.write("internal/co/cart/new_test.go", go_test("TestNew", 9))
        out = self.assertPasses("--edges", "map")
        self.assertIn("new_red=1 turned_green=1", out)

    def test_unpaired_new_red_exceeds_budget(self):
        self.write("internal/co/cart/new_test.go", go_test("TestNew", 9))
        out = self.assertFails("red budget exceeded", "--edges", "map")
        self.assertNotIn("without a failing test", out)

    def test_broken_locked_test_is_named(self):
        self.replace("internal/co/cart/cart.go", "a + b", "a - b")
        self.assertFails("locked test no longer passes (fail): example.com/m/internal/co/cart::TestAdd",
                         "--edges", "map")

    def test_crashed_testmain_still_fails(self):
        self.write("internal/co/cart/main_test.go",
                   'package cart\n\nimport (\n\t"os"\n\t"testing"\n)\n\n'
                   "func TestMain(m *testing.M) {\n\tm.Run()\n\tos.Exit(3)\n}\n")
        self.assertFails("package failed without a failing test", "--edges", "map")

    # Short commands -----------------------------------------------------

    def run_sl(self, *args: str) -> tuple[int, str]:
        proc = subprocess.run([str(SCRIPTS / "verify_component.sh"), *args], cwd=self.repo,
                              env=ENV, capture_output=True, text=True, check=False)
        return proc.returncode, proc.stdout + proc.stderr

    def test_start_and_default_map_replace_the_flags(self):
        self.git("mv", "map", ".seamloop-edges")
        self.commit()
        code, out = self.run_sl("go", self.target)
        self.assertEqual(code, 0, out)
        self.assertIn("no slice base", out)
        self.assertEqual(self.run_sl("start")[0], 0)
        code, out = self.run_sl("go", self.target, "--strict")
        self.assertEqual(code, 0, out)
        self.assertIn("locked=1", out)
        self.replace(".seamloop-edges", "feature", "# touched\nfeature")
        code, out = self.run_sl("go", self.target)
        self.assertEqual(code, 1, out)
        self.assertIn("the map changed", out)

    def test_recorded_base_from_another_branch_is_refused(self):
        self.git("checkout", "-q", "-b", "other")
        self.write("x", "x")
        self.commit()
        self.run_sl("start")
        self.git("checkout", "-q", "-")
        code, out = self.run_sl("go", self.target, "--edges", "map")
        self.assertEqual(code, 2, out)
        self.assertIn("not in this branch's history", out)

    def test_strict_needs_only_the_target_built(self):
        self.write("map", self.files["map"] + "component ./internal/co/pay adapter\n")
        self.base = self.commit()
        self.assertFails("declared but not built: ./internal/co/pay", "--edges", "map", "--strict")
        self.target = "./internal/co/cart"
        self.assertIn("not built yet: ./internal/co/pay", self.assertPasses("--edges", "map", "--strict"))

    # The slice's spec ---------------------------------------------------

    def test_base_that_does_not_compile_fails(self):
        self.write("internal/co/cart/red_test.go", go_test("TestRed", 2).replace("Add(", "NotYet("))
        self.base = self.commit()
        self.write("internal/co/cart/red_test.go", go_test("TestTrivial", 2))
        for opts in ((), ("--strict",)):
            with self.subTest(opts):
                out = self.assertFails("the base does not compile", "--edges", "map", *opts)
                self.assertIn("undefined: NotYet", out)

    def test_base_cut_short_by_a_panic_fails(self):
        self.write("internal/co/cart/a_test.go",
                   'package cart\n\nimport "testing"\n\nfunc TestStub(t *testing.T) {\n\tpanic("todo")\n}\n')
        self.base = self.commit()
        out = self.assertFails("stopped these tests from running", "--edges", "map")
        self.assertIn("cart::TestAdd", out)

    def test_panicking_last_test_is_a_usable_base(self):
        self.write("internal/co/cart/z_test.go",
                   'package cart\n\nimport "testing"\n\nfunc TestStub(t *testing.T) {\n\tpanic("todo")\n}\n')
        self.base = self.commit()
        self.assertPasses("--edges", "map")

    def test_deleted_skeleton_warns_then_fails_strict(self):
        self.write("internal/co/cart/red_test.go", go_test("TestRed", 9))
        self.base = self.commit()
        (self.repo / "internal/co/cart/red_test.go").unlink()
        self.assertIn("--strict will fail", self.assertPasses("--edges", "map"))
        self.assertFails("must exist and pass (missing)", "--edges", "map", "--strict")

    def test_skipped_skeleton_fails_strict(self):
        self.write("internal/co/cart/red_test.go", go_test("TestRed", 9))
        self.base = self.commit()
        self.replace("internal/co/cart/red_test.go", "\tif", '\tt.Skip("later")\n\tif')
        self.assertFails("must exist and pass (skip)", "--edges", "map", "--strict")

    def test_rewritten_skeleton_is_printed(self):
        self.write("internal/co/cart/red_test.go", go_test("TestRed", 9))
        self.base = self.commit()
        self.write("internal/co/cart/red_test.go", go_test("TestRed", 2))
        self.assertIn("rewritten, review it", self.assertPasses("--edges", "map", "--strict"))

    def test_skeleton_turned_green_passes_strict(self):
        self.write("internal/co/cart/red_test.go", go_test("TestRed", 3))
        self.base = self.commit()
        self.replace("internal/co/cart/cart.go", "return a + b", "if a == 1 && b == 1 { return 3 }; return a + b")
        self.assertNotIn("WARNING", self.assertPasses("--edges", "map", "--strict"))

    # Frozen files -------------------------------------------------------

    def test_map_is_frozen_however_its_path_is_spelled(self):
        (self.repo / "alias").symlink_to("map")
        self.base = self.commit()
        self.replace("map", "feature", "# touched\nfeature")
        for spelling in ("map", "./map", "internal/../map", str(self.repo / "map"), "alias"):
            with self.subTest(spelling):
                self.assertFails("the map changed", "--edges", spelling)

    def test_map_is_frozen_when_run_from_a_subdirectory(self):
        for path in self.files:
            self.write(f"svc/{path}", self.files[path])
        self.base = self.commit()
        svc = self.repo / "svc"
        self.assertPasses("--edges", "map", cwd=svc)
        self.replace("svc/map", "feature", "# touched\nfeature")
        self.assertFails("the map changed", "--edges", "map", cwd=svc)

    def test_committed_map_change_fails(self):
        self.replace("map", "feature", "# touched\nfeature")
        self.commit()
        self.assertFails("the map changed", "--edges", "./map")

    def test_ignored_map_warns(self):
        self.write(".gitignore", "local.map\n")
        self.base = self.commit()
        shutil.copy(self.repo / "map", self.repo / "local.map")
        self.assertIn("map is not tracked", self.assertPasses("--edges", "local.map"))

    def test_moving_a_cassette_away_fails(self):
        old = "frozen file changed: internal/co/cassettes/x.json"
        self.git("mv", "internal/co/cassettes", "internal/co/old")
        with self.subTest("staged"):
            self.assertFails(old, "--edges", "map")
        self.commit()
        with self.subTest("committed"):
            self.assertFails(old, "--edges", "map")

    def test_lock_glob_is_frozen(self):
        self.replace("internal/co/cart/cart.go", "a + b", "b + a")
        self.assertFails("frozen file changed: internal/co/cart/cart.go",
                         "--edges", "map", "--lock", "*/cart.go")


PANIC_TEST = """
    #[test]
    #[should_panic]
    fn panics() {
        assert_eq!(add(1, 2), 4);
    }
"""


@needs("cargo")
class RustGate(GateCase):
    lang = "rust"
    target = "cart"
    files = {
        ".gitignore": "target\n",
        "Cargo.toml": '[package]\nname = "rs"\nversion = "0.1.0"\nedition = "2021"\n',
        "Cargo.lock": 'version = 3\n\n[[package]]\nname = "rs"\nversion = "0.1.0"\n',
        "src/lib.rs": "pub mod cart;\n",
        "src/cart.rs": (
            "pub fn add(a: i32, b: i32) -> i32 {\n    a + b\n}\n\n"
            "#[cfg(test)]\nmod tests {\n    use super::*;\n\n"
            "    #[test]\n    fn adds() {\n        assert_eq!(add(1, 2), 3);\n    }\n"
            + PANIC_TEST + "}\n"
        ),
    }

    def test_clean_tree_passes_and_locks_should_panic(self):
        self.assertIn("locked=2", self.assertPasses())

    def test_broken_code_fails_on_every_run(self):
        # The edit predates the base build, so a shared target dir looks fresh on run 2.
        self.replace("src/cart.rs", "a + b", "a - b")
        time.sleep(1.1)
        for run in (1, 2):
            with self.subTest(run=run):
                self.assertFails("locked test no longer passes")

    def test_worktrees_do_not_share_binaries(self):
        other = self.repo.parent / "other"
        self.git("worktree", "add", "-q", "--detach", str(other))
        src = other / "src/cart.rs"
        src.write_text(src.read_text().replace("a + b", "a - b"))
        time.sleep(1.1)
        self.assertPasses()
        self.assertFails("locked test no longer passes", cwd=other)

    def test_deleted_should_panic_test_fails(self):
        self.replace("src/cart.rs", PANIC_TEST, "")
        out = self.assertFails("locked test missing")
        self.assertTrue(re.search(r"missing.*cart::tests::panics", out), out)

    def test_base_that_does_not_compile_fails(self):
        self.replace("src/cart.rs", "assert_eq!(add(1, 2), 3)", "assert_eq!(not_yet(1, 2), 3)")
        self.base = self.commit()
        self.replace("src/cart.rs", "assert_eq!(not_yet(1, 2), 3)", "assert!(true)")
        self.assertFails("the base does not compile")

    def test_deleted_skeleton_fails_strict(self):
        red = "    #[test]\n    fn red() {\n        assert_eq!(add(1, 2), 4);\n    }\n"
        self.replace("src/cart.rs", PANIC_TEST, PANIC_TEST + red)
        self.base = self.commit()
        self.replace("src/cart.rs", red, "")
        self.assertFails("must exist and pass (missing)", "--strict")


class KotlinGate(GateCase):
    lang = "kotlin"
    target = "com.acme.co"
    files = {
        "src/main/kotlin/com/acme/co/cart/Cart.kt": "package com.acme.co.cart\n\nclass Cart\n",
        "map": "feature co com.acme.co\ncomponent com.acme.co.cart core\n",
    }

    def test_clean_tree_passes(self):
        self.assertPasses("--edges", "map")

    def test_strict_needs_only_the_target_built(self):
        self.write("map", self.files["map"] + "component com.acme.co.pay adapter\n")
        self.assertFails("declared but not built: com.acme.co.pay", "--edges", "map", "--strict")
        self.target = "com.acme.co.cart"
        self.assertPasses("--edges", "map", "--strict")

    def test_effect_in_core_fails(self):
        self.write("src/main/kotlin/com/acme/co/cart/Cart.kt",
                   "package com.acme.co.cart\n\nimport java.io.File\n\nclass Cart(val f: File)\n")
        self.assertFails("imports the effect java.io", "--edges", "map")


if __name__ == "__main__":
    unittest.main()
