"""Pressing a record's pill leaves its row where it is, and a confirmed delete closes the trash can's lid before the
row goes (as Cancel does), with the card going back into the button it came from."""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "roadsense")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class RecordPillPress(unittest.TestCase):
    def test_the_wave_of_light_is_outside_the_pills_layout(self):
        css = read("static", "style.css")
        # the rule that takes the wave out of the layout (position: absolute) and plays it covers the record's pill
        rule = re.search(r"([^{}]*)\{\s*position: absolute; left: var\(--wx, 50%\)", css)
        self.assertIsNotNone(rule)
        self.assertIn("a.rec .wave", rule.group(1))
        self.assertIn(".btn .wave", rule.group(1))
        self.assertIn("html[data-theme=dark] a.rec .wave", css)

    def test_a_wave_never_stays_or_takes_space(self):
        js = read("static", "glass.js")
        start = js.index("var RIPPLE = BUTTONS")
        block = js[start:js.index("}, { passive: true });", start)]
        self.assertIn('w.style.position = "absolute";', block)
        self.assertIn("setTimeout(gone, 1200);", block)        # gone even if no animation plays on it


class ConfirmedDelete(unittest.TestCase):
    def setUp(self):
        self.js = read("static", "confirm.js")
        start = self.js.index("function finish(answer)")
        self.finish = self.js[start:self.js.index("function ask(opts)", start)]

    def test_the_lid_closes_before_the_row_goes(self):
        yes = self.finish[:self.finish.index("if (answer && !calm) {")]
        can = yes[yes.index('if (btn.querySelector(".trash")) {'):]
        self.assertIn("setTimeout(function () { lid(btn, false); }, LID_AT);", can)
        # the row (or the page) goes only once the lid has landed
        self.assertIn("then = function () { setTimeout(function () { done(true); }, LID_LANDED - CARD_GONE); };", can)
        at = {k: int(v) for k, v in re.findall(r"(LID_AT|CARD_GONE|LID_LANDED) = (\d+)", self.js)}
        self.assertLess(at["LID_AT"], at["CARD_GONE"])
        self.assertGreaterEqual(at["LID_LANDED"] - at["LID_AT"], 350)   # the lid's spring has shut it by then

    def test_cancel_still_closes_it_and_nothing_leaves_it_open(self):
        no = self.finish[self.finish.rindex("// no: the card shrinks back"):]
        self.assertIn("lid(btn, false); }, LID_AT);", no)
        self.assertIn("lid(btn, false);                    // (yes or no", self.finish)
        self.assertNotIn("A delete\n      // keeps its lid open", self.finish)

    def test_the_card_goes_all_the_way_into_the_button(self):
        for prop in ('"--bx"', '"--by"', '"--bs"'):
            self.assertIn(prop, self.js)
        css = read("static", "style.css")
        self.assertIn("@keyframes rs-back { to { opacity: 0; transform: translate(var(--bx, 0px), var(--by, 0px)) scale(var(--bs, .2)); } }", css)

    def test_the_list_comes_back_where_it_was(self):
        self.assertIn("function () { keepPlace(); form.submit(); }", self.js)
        self.assertIn('sessionStorage.setItem("roadsense-keep-scroll"', self.js[self.js.index("function keepPlace()"):])


if __name__ == "__main__":
    unittest.main()
