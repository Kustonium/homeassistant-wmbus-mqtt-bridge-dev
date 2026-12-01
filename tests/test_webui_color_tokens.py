#!/usr/bin/env python3
"""Web UI colours live in one place: the :root block of app.css.

Every colour is a CSS variable, so a skin only has to change the values in
:root. A literal colour that creeps back into a rule or into a style string
of app.js would stay the same in every skin.

The skins are `:root[data-theme="light"]` and `:root[data-theme="contrast"]`
blocks that follow the default (dark) :root. They are the only other place a
literal colour may live, and each must give a value to every variable that
has a literal value in the default :root.

An attribute like fill="..." or stroke="..." cannot take var(--x); app.js
writes those as style="fill:..." / style="stroke:...".
"""

import re
import unittest
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "rootfs" / "usr" / "share" / "wmbus-webui" / "assets"
CSS = (ASSETS / "app.css").read_text(encoding="utf-8")
JS = (ASSETS / "app.js").read_text(encoding="utf-8")

# Literal colours that are allowed outside :root, each with the reason.
# Empty on purpose: there is none today.
CSS_ALLOWED = {}
JS_ALLOWED = {}

# Variables used but never declared in CSS. "mono" is a font stack;
# "scroll-top-offset" is set at run time by syncTopScrollbars() (not a colour).
# "border" is a bug that was already there (border-top: ... var(--border) in the
# restart block of app.js): it is not defined, so the line is not drawn. Fixing
# it would change the look, so it is only listed here.
OPTIONAL_VARS = {"mono", "scroll-top-offset", "border"}

# #rgb / #rrggbb / #rrggbbaa. A 4-digit "#1859" is an issue number in a
# comment, not a colour, so only these lengths count.
HEX = re.compile(r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
# rgb()/rgba()/hsl()/hsla() with a literal number. app.js builds the heat map
# colours as rgb(${...}) from number triples (computed, not a literal).
FUNC = re.compile(r"(?<![\w-])(?:rgba?|hsla?)\(\s*[\d.]")
VAR_USE = re.compile(r"var\(\s*--([a-z0-9-]+)")


SKIN_BLOCK = re.compile(r':root\[data-theme="([a-z-]+)"\]\s*\{(.*?)\n\}', re.S)
VAR_DEF = re.compile(r"^\s*--([a-z0-9-]+)\s*:\s*([^;]+);", re.M)


def split_root(css):
    start = css.index(":root")
    end = css.index("\n}", start)
    return css[start:end], css[:start] + css[end + 2:]


ROOT, CSS_AFTER_ROOT = split_root(CSS)
DEFS = dict(VAR_DEF.findall(ROOT))
SKIN_BLOCKS = {m.group(1): m.group(2) for m in SKIN_BLOCK.finditer(CSS_AFTER_ROOT)}
SKINS = {name: dict(VAR_DEF.findall(body)) for name, body in SKIN_BLOCKS.items()}
# The rules of app.css without :root and without the skin blocks.
CSS_REST = SKIN_BLOCK.sub("", CSS_AFTER_ROOT)

# Variables with a literal value in :root that a skin may leave to the default,
# each with the reason. Empty on purpose: every skin sets every literal.
SKIN_SHARED = {}


def literals(text, allowed):
    found = [m.group(0) for m in HEX.finditer(text)] + [m.group(0) for m in FUNC.finditer(text)]
    return sorted(x for x in found if x.lower() not in allowed)


class ColorTokensTest(unittest.TestCase):
    def test_root_block_defines_tokens(self):
        # The 13 original variables plus the colour tokens.
        self.assertGreater(len(DEFS), 100)
        for name in ("bg", "panel", "text", "accent", "shadow"):
            self.assertIn(name, DEFS)

    def test_css_has_no_literal_colors_outside_root(self):
        self.assertEqual(literals(CSS_REST, CSS_ALLOWED), [])

    def test_js_has_no_literal_colors(self):
        self.assertEqual(literals(JS, JS_ALLOWED), [])

    def test_every_var_used_is_defined(self):
        # A variable set inline ("--c:" per board, "--d:" per line) counts.
        local = set(re.findall(r"(?<![\w-])--([a-z][a-z0-9-]*)\s*:", CSS_REST + JS))
        known = set(DEFS) | local | OPTIONAL_VARS
        for label, text in (("app.css", CSS_REST), ("app.js", JS)):
            used = set(VAR_USE.findall(text))
            self.assertEqual(sorted(used - known), [], f"{label}: undefined variables")

    def test_skins_exist(self):
        self.assertEqual(sorted(SKINS), ["contrast", "light"])

    def test_every_literal_token_is_set_in_every_skin(self):
        literal = {n for n, v in DEFS.items() if not v.strip().startswith("var(")} - set(SKIN_SHARED)
        for skin, vals in SKINS.items():
            self.assertEqual(sorted(literal - set(vals)), [], f"{skin}: literal tokens without a value")
            self.assertEqual(sorted(set(vals) - set(DEFS)), [], f"{skin}: tokens that :root does not define")
            for name, value in vals.items():
                self.assertFalse(value.strip().startswith("var("), f"{skin}: --{name} is an alias; aliases stay in :root")

    def test_skins_set_color_scheme(self):
        # Scrollbars and form controls follow color-scheme.
        for skin, scheme in (("light", "light"), ("contrast", "dark")):
            block = SKIN_BLOCKS[skin]
            self.assertRegex(block, r"color-scheme:\s*%s;" % scheme)

    def test_skin_literals_are_valid_colours(self):
        ok = re.compile(r"#[0-9a-fA-F]{6}|rgba?\([\d.,\s]+\)|\d+px \d+px \d+px rgba\([\d.,\s]+\)")
        for skin, vals in SKINS.items():
            for name, value in vals.items():
                self.assertRegex(value.strip(), ok, f"{skin}: --{name}")

    def test_theme_attribute_is_set_before_first_paint(self):
        html = (ASSETS.parent / "index.html").read_text(encoding="utf-8")
        head = html[html.index("<head>"):html.index("</head>")]
        self.assertIn("wmbus-webui-theme", head)
        self.assertLess(head.index("wmbus-webui-theme"), head.index("app.css"))
        self.assertIn("wmbus-webui-theme", JS)

    def test_aliases_point_at_defined_tokens(self):
        for name, value in DEFS.items():
            m = re.fullmatch(r"\s*var\(\s*--([a-z0-9-]+)\s*\)\s*", value)
            if m:
                self.assertIn(m.group(1), DEFS, f"--{name} aliases a missing token")
                self.assertNotEqual(m.group(1), name)

    def test_svg_paint_attributes_carry_no_variable(self):
        # fill="var(--x)" / stroke="var(--x)" is ignored by browsers.
        self.assertEqual(re.findall(r'(?<![-\w])(?:fill|stroke|stop-color)="[^"]*var\(', JS), [])
        # app.js builds them from template values: fill="${c}" would receive
        # "var(--x)" at run time.
        self.assertEqual(re.findall(r'(?<![-\w])(?:fill|stroke|stop-color)=\\?"\$\{', JS), [])


if __name__ == "__main__":
    unittest.main()
