#!/usr/bin/env python3
"""Web UI colours live in one place: the :root block of app.css.

Every colour is a CSS variable, so a skin only has to change the values in
:root. A literal colour that creeps back into a rule or into a style string
of app.js would stay the same in every skin.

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


def split_root(css):
    start = css.index(":root")
    end = css.index("\n}", start)
    return css[start:end], css[:start] + css[end + 2:]


ROOT, CSS_REST = split_root(CSS)
DEFS = dict(re.findall(r"^\s*--([a-z0-9-]+)\s*:\s*([^;]+);", ROOT, re.M))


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
