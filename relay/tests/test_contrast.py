"""Readable text on the dark chips and the local page (25 Dec 2026, rule 246: "make sure the font colors dont get hidden
in the dark bg"): every colour changed for that is read from its source file and checked for at least 4.5:1."""
import re
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent


def read(*parts: str) -> str:
    return HERE.joinpath(*parts).read_text(encoding="utf-8")


def rgb(colour: str) -> tuple:
    if colour.startswith("#"):
        return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return tuple(int(v) for v in re.findall(r"\d+", colour)[:3])


def ratio(a, b) -> float:
    def lum(c):
        r, g, bl = [v / 255 / 12.92 if v / 255 <= 0.04045 else ((v / 255 + 0.055) / 1.055) ** 2.4 for v in c]
        return 0.2126 * r + 0.7152 * g + 0.0722 * bl
    lo, hi = sorted((lum(a), lum(b)))
    return (hi + 0.05) / (lo + 0.05)


def bright(c, k: float) -> tuple:
    return tuple(min(255, v * k) for v in c)


def rule(css: str, selector: str) -> str:
    """The body of the one rule whose selector list ends with exactly this selector."""
    found = re.findall(r"(?:^|\n|, )[ \t]*" + re.escape(selector) + r" \{([^}]*)\}", css)
    assert len(found) == 1, (selector, found)
    return found[0]


def var(css: str, name: str) -> tuple:
    return rgb(re.search(r"--%s: (#[0-9a-f]{6});" % name, css).group(1))


class ChipContrast(unittest.TestCase):
    def setUp(self):
        self.css = read("ext", "chip.css")
        self.fill = rgb(re.search(r"var HEAT_COLORS = \['(#[0-9a-f]{6})'", read("ext", "logic.js")).group(1))
        self.words = (var(self.css, "sui-text"), var(self.css, "sui-white"))

    def test_the_words_on_the_picked_cell_and_under_the_pointer(self):
        hover = float(re.search(r"brightness\(([\d.]+)\)",
                                rule(self.css, "#relay-chip .relay-grid td button.relay-rec:hover")).group(1))
        for words in self.words:
            self.assertGreaterEqual(ratio(words, self.fill), 4.5)
            self.assertGreaterEqual(ratio(bright(words, hover), bright(self.fill, hover)), 4.5)
        self.assertIn("color: var(--sui-text)", rule(self.css, "#relay-chip .relay-cur"))      # the word "now"

    def test_the_desk_helper_has_the_same_picked_fill(self):
        first = re.search(r"\$rgb = @\(@\((\d+), (\d+), (\d+)\)", read("deskhelper", "DeskHelper.ps1")).groups()
        self.assertEqual(tuple(int(v) for v in first), self.fill)

    def test_a_cell_the_app_does_not_offer_is_dim_and_never_faded(self):
        off = rule(self.css, "#relay-chip button.relay-na:hover")
        self.assertNotIn("opacity", off)
        self.assertIn("border-color: transparent", off)
        self.assertIn("color: var(--sui-dim)", off)
        self.assertIn("color: var(--sui-dim)", rule(self.css, "#relay-chip button.relay-na .relay-cur"))
        self.assertGreaterEqual(ratio(var(self.css, "sui-dim"), var(self.css, "sui-panel-2")), 4.5)

    def test_the_follow_up_placeholders(self):
        free = read("ext", "freechat.css")
        panel = self.css[self.css.index("#relay-free {"):]
        for css, selector, sheet, back in ((self.css, "#relay-free .relay-free-input::placeholder", panel, "sui-black"),
                                           (free, ".fc-ask textarea::placeholder", free, "sui-panel")):
            body = rule(css, selector)
            self.assertIn("color: var(--sui-dim); opacity: 1;", body)
            self.assertGreaterEqual(ratio(var(sheet, "sui-dim"), var(sheet, back)), 4.5)


class PageContrast(unittest.TestCase):
    def setUp(self):
        self.page = read("web", "index.html")
        light, dark = self.page.split("@media (prefers-color-scheme: dark)")
        self.themes = (light, dark.split("* { box-sizing")[0])

    def test_the_cloud_badge(self):
        for theme in self.themes:
            self.assertGreaterEqual(ratio(var(theme, "cloud"), var(theme, "bg")), 4.5)

    def test_a_switched_off_button_and_the_message_placeholder(self):
        off = rule(self.page, ".btn.primary:disabled")
        self.assertNotIn("opacity", off)
        self.assertIn("background: var(--surface-2)", off)
        self.assertIn("color: var(--muted)", off)
        self.assertIn("color: var(--muted); opacity: 1;", rule(self.page, "#input::placeholder"))
        for theme in self.themes:
            for back in ("surface-2", "bg"):
                self.assertGreaterEqual(ratio(var(theme, "muted"), var(theme, back)), 4.5)


if __name__ == "__main__":
    unittest.main()
