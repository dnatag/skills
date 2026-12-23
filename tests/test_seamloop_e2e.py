"""End-to-end: build a whole feature the way SKILL.md tells an agent to.

Each test follows the loop (map, contract, start, build, --strict, next slice)
from an installed copy of the skill, reached through a symlink, in a repo whose
path has a space. The maps come from the docs, so a broken example fails here.
"""

import re
import shutil
import subprocess
import unittest
from pathlib import Path

from test_seamloop_gate import ENV, SCRIPTS, GateCase, needs

ROOT = Path(__file__).resolve().parent.parent


def doc_map(doc: str, root: str) -> str:
    """The example map for a feature root, exactly as printed in a doc."""
    for block in re.findall(r"```text\n(.*?)```", (ROOT / doc).read_text(), re.S):
        if re.search(rf"^\s*feature checkout {re.escape(root)}\s", block, re.M):
            return block
    raise AssertionError(f"no example map for {root} in {doc}")


class Loop(GateCase):
    repo_name = "my repo"

    def setUp(self) -> None:
        super().setUp()
        home = self.repo.parent / "home"
        shutil.copytree(SCRIPTS, home / ".agents/skills/seamloop/scripts")
        (home / ".claude/skills").mkdir(parents=True)
        (home / ".claude/skills/seamloop").symlink_to("../../.agents/skills/seamloop")
        self.sl = home / ".claude/skills/seamloop/scripts/verify_component.sh"

    def run_sl(self, *args: str) -> tuple[int, str]:
        proc = subprocess.run([str(self.sl), *args], cwd=self.repo, env=ENV,
                              capture_output=True, text=True, check=False)
        return proc.returncode, proc.stdout + proc.stderr

    def ok(self, *args: str) -> str:
        code, out = self.run_sl(*args)
        self.assertEqual(code, 0, out)
        return out

    def fails(self, expected: str, *args: str) -> None:
        code, out = self.run_sl(*args)
        self.assertEqual(code, 1, out)
        self.assertIn(expected, out)

    def slice(self, target: str, contract: dict[str, str], build: dict[str, str]) -> None:
        """One slice: commit red skeletons on stubs, start, turn them green, merge."""
        for path, text in contract.items():
            self.write(path, text)
        self.commit()
        self.assertNotIn("WARNING", self.ok("start"))

        self.assertIn("red_now=1 new_red=0", self.ok(self.lang, target))
        self.fails("nothing merged is red", self.lang, target, "--strict")

        for path, text in build.items():
            self.write(path, text)
        self.assertIn("red_now=0 new_red=0 turned_green=1", self.ok(self.lang, target))
        self.assertNotIn("WARNING", self.ok(self.lang, target, "--strict"))
        self.commit()
        self.ok(self.lang, target, "--strict")


@needs("go")
class GoFeature(Loop):
    lang = "go"
    files = {
        "go.mod": "module example.com/shop\n\ngo 1.21\n",
        ".seamloop-edges": doc_map("skills/seamloop/SKILL.md", "./internal/checkout"),
    }

    def test_feature_slice_by_slice(self):
        co = "internal/checkout"
        cart = "package cart\n\n// Total sums prices in cents.\nfunc Total(prices []int) int {\n%s}\n"
        self.slice("./internal/checkout/cart", {
            f"{co}/cart/cart.go": cart % "\treturn 0\n",
            f"{co}/cart/cart_test.go": (
                'package cart\n\nimport "testing"\n\nfunc TestTotal(t *testing.T) {\n'
                "\tif got := Total([]int{2, 3}); got != 5 {\n\t\tt.Fatal(got)\n\t}\n}\n"),
        }, {
            f"{co}/cart/cart.go": cart % "\tsum := 0\n\tfor _, p := range prices {\n\t\tsum += p\n\t}\n\treturn sum\n",
        })

        order = (
            'package order\n\nimport "example.com/shop/internal/checkout/cart"\n\n'
            "// Charge is one payment request.\ntype Charge struct{ Cents int }\n\n"
            "// Payments is the Port that takes money.\ntype Payments interface {\n\tPay(c Charge) error\n}\n\n"
            "// Place charges the cart total.\nfunc Place(p Payments, prices []int) error {\n"
            "\treturn p.Pay(Charge{Cents: %s})\n}\n")
        self.slice("./internal/checkout/order", {
            f"{co}/order/order.go": order % "0 * cart.Total(prices)",
            f"{co}/order/order_test.go": (
                'package order\n\nimport "testing"\n\ntype fake struct{ got int }\n\n'
                "func (f *fake) Pay(c Charge) error { f.got = c.Cents; return nil }\n\n"
                "func TestPlace(t *testing.T) {\n\tf := &fake{}\n"
                "\tif err := Place(f, []int{2, 3}); err != nil || f.got != 5 {\n\t\tt.Fatal(err, f.got)\n\t}\n}\n"),
        }, {f"{co}/order/order.go": order % "cart.Total(prices)"})

        self.fails("declared but not built: ./internal/checkout/payments",
                   "go", "./internal/checkout", "--strict")

        pay = (
            'package payments\n\nimport (\n\t"os"\n\t"strconv"\n\n'
            '\t"example.com/shop/internal/checkout/order"\n)\n\n'
            "// Ledger appends charges to a file.\ntype Ledger struct{ Path string }\n\n"
            "var _ order.Payments = Ledger{}\n\n"
            "// Pay records the charge.\nfunc (l Ledger) Pay(c order.Charge) error {\n"
            "\treturn os.WriteFile(l.Path, []byte(%s), 0o600)\n}\n")
        self.slice("./internal/checkout/payments", {
            f"{co}/payments/ledger.go": pay % 'strconv.Itoa(0*c.Cents)',
            f"{co}/payments/ledger_test.go": (
                'package payments\n\nimport (\n\t"os"\n\t"path/filepath"\n\t"testing"\n\n'
                '\t"example.com/shop/internal/checkout/order"\n)\n\n'
                "func TestPay(t *testing.T) {\n\tpath := filepath.Join(t.TempDir(), \"l\")\n"
                "\tif err := (Ledger{path}).Pay(order.Charge{Cents: 5}); err != nil {\n\t\tt.Fatal(err)\n\t}\n"
                "\tif b, _ := os.ReadFile(path); string(b) != \"5\" {\n\t\tt.Fatalf(\"%s\", b)\n\t}\n}\n"),
        }, {f"{co}/payments/ledger.go": pay % "strconv.Itoa(c.Cents)"})

        self.ok("go", "./internal/checkout", "--strict")

        # The finished feature still rejects what the skill forbids.
        self.replace(f"{co}/cart/cart.go", "sum += p", "sum -= p")
        self.fails("cart::TestTotal", "go", "./internal/checkout")
        self.git("checkout", "-q", ".")
        self.replace(f"{co}/cart/cart.go", "package cart\n", 'package cart\n\nimport _ "os"\n')
        self.fails("imports the effect os", "go", "./internal/checkout/cart")
        self.git("checkout", "-q", ".")
        self.ok("go", "./internal/checkout", "--strict")


@needs("cargo")
class RustFeature(Loop):
    lang = "rust"
    files = {
        ".gitignore": "target\n",
        "Cargo.toml": '[package]\nname = "shop"\nversion = "0.1.0"\nedition = "2021"\n',
        "Cargo.lock": 'version = 3\n\n[[package]]\nname = "shop"\nversion = "0.1.0"\n',
        "src/lib.rs": "",
    }

    def test_feature_slice_by_slice(self):
        cart = (
            "/// Sums prices in cents.\npub fn total(prices: &[i32]) -> i32 {\n    %s\n}\n\n"
            "#[cfg(test)]\nmod tests {\n    use super::*;\n\n    #[test]\n    fn sums() {\n"
            "        assert_eq!(total(&[2, 3]), 5);\n    }\n}\n")
        self.slice("cart", {
            "src/lib.rs": "pub mod cart;\n",
            "src/cart.rs": cart % "prices.len() as i32",
        }, {"src/cart.rs": cart % "prices.iter().sum()"})

        order = (
            "use crate::cart;\n\n/// The Port that takes money.\npub trait Payments {\n"
            "    fn pay(&mut self, cents: i32);\n}\n\n"
            "/// Charges the cart total.\npub fn place(p: &mut dyn Payments, prices: &[i32]) {\n    p.pay(%s);\n}\n")
        self.slice("order", {
            "src/lib.rs": "pub mod cart;\npub mod order;\n",
            "src/order.rs": order % "cart::total(prices) + 1",
            "tests/order_integration.rs": (
                "use shop::order::{place, Payments};\n\nstruct Fake(i32);\n\nimpl Payments for Fake {\n"
                "    fn pay(&mut self, cents: i32) {\n        self.0 = cents;\n    }\n}\n\n"
                "#[test]\nfn charges_total() {\n    let mut f = Fake(0);\n    place(&mut f, &[2, 3]);\n"
                "    assert_eq!(f.0, 5);\n}\n"),
        }, {"src/order.rs": order % "cart::total(prices)"})

        # Green at the next slice's base, so now locked.
        self.ok("start")
        self.replace("src/order.rs", "p.pay(cart::total(prices))", "p.pay(-cart::total(prices))")
        for _ in range(2):  # never green on a repeat run
            self.fails("order_integration.rs::charges_total", "rust", "order")
        self.git("checkout", "-q", ".")
        self.ok("rust", "order", "--strict")


class KotlinFeature(Loop):
    lang = "kotlin"
    files = {".seamloop-edges": doc_map("README.md", "com.acme.checkout")}

    def test_feature_slice_by_slice(self):
        src = "src/main/kotlin/com/acme/checkout"
        slices = {
            "cart": "class Cart\n",
            "order": "import com.acme.checkout.cart.Cart\n\ninterface Payments {\n    fun pay(cart: Cart)\n}\n",
            "payments": ("import com.acme.checkout.order.Payments\nimport java.io.File\n\n"
                         "abstract class Ledger(val file: File) : Payments\n"),
        }
        for name, body in slices.items():
            self.ok("start")
            self.write(f"{src}/{name}/{name.title()}.kt", f"package com.acme.checkout.{name}\n\n{body}")
            self.ok("kotlin", f"com.acme.checkout.{name}", "--strict")
            self.commit()
        self.ok("kotlin", "com.acme.checkout", "--strict")
        self.replace(f"{src}/order/Order.kt", "import com.acme.checkout.cart.Cart",
                     "import com.acme.checkout.cart.Cart\nimport com.acme.checkout.payments.Ledger")
        self.fails("imports the adapter com.acme.checkout.payments", "kotlin", "com.acme.checkout.order")


if __name__ == "__main__":
    unittest.main()
