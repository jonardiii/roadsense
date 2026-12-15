"""The melting glass (static/liquid.js) is on every page, and the pieces that use it are wired to it."""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "roadsense")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class LiquidGlass(unittest.TestCase):
    def test_every_page_loads_it_before_the_scripts_that_use_it(self):
        base = read("templates", "base.html")
        at = {name: base.index(f"filename='{name}'") for name in ("liquid.js", "glass.js", "island.js", "banners.js")}
        self.assertLess(at["liquid.js"], min(at["glass.js"], at["island.js"], at["banners.js"]))

    def test_the_neck_and_its_glass(self):
        js = read("static", "liquid.js")
        self.assertIn("window.RSLiquid = { neck: neck, layer: layer, ease: ease }", js)
        css = read("static", "style.css")
        for cls in (".lq-neck", ".lq-banner", ".lq-list", ".isl-drop-ink"):
            self.assertIn(cls, css)
        # it never moves for someone who asked for less motion
        self.assertIn("window.RSLiquid && !calm", read("static", "banners.js"))
        self.assertIn("if (!window.RSLiquid || calm) return;", read("static", "glass.js"))
        self.assertIn("if (!shown || big || mode !== \"media\" || calm || !island) return;", read("static", "island.js"))

    def test_a_new_violation_reaches_the_island(self):
        self.assertIn('"rs-new-violation"', read("static", "banners.js"))
        self.assertIn('document.addEventListener("rs-new-violation"', read("static", "island.js"))

    def test_live_dots_are_moved_by_the_graphics_card(self):
        css = read("static", "style.css")
        self.assertIn("@keyframes dot-ring", css)
        # the old shadow pulses are switched off where the ring takes over
        tail = css[css.index("live dots: the signal going out"):]
        self.assertIn("animation: none; position: relative;", tail)

    def test_glass_is_closer_to_neutral(self):
        css = read("static", "style.css")
        glows = re.findall(r"inset -?7px 0 1[02]px -[89]px rgba\((?:90|120|150), (?:160|190|195), 255, ([0-9.]+)\)", css)
        self.assertTrue(glows)
        self.assertLessEqual(max(float(a) for a in glows), 0.45)          # (they were .55 to .7)


if __name__ == "__main__":
    unittest.main()
