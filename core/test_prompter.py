import unittest
from pathlib import Path

from prompter import Prompter, Section, Shoot, paginate, text_cols, wrap_text

SAMPLE = Path(__file__).with_name("sample-shoot.json")


class PrompterTest(unittest.TestCase):
    def setUp(self):
        self.p = Prompter(Shoot.load(SAMPLE))

    def test_starts_on_first_hook(self):
        s = self.p.state()
        self.assertEqual((s["video"]["index"], s["section"]["label"]), (1, "Hook 1"))
        self.assertFalse(s["at_end"])

    def test_next_crosses_into_next_video(self):
        for _ in range(5):
            s = self.p.apply("next")
        self.assertEqual((s["video"]["index"], s["section"]["index"]), (2, 1))

    def test_back_crosses_into_previous_video_last_section(self):
        self.p.apply("next_video")
        s = self.p.apply("back")
        self.assertEqual((s["video"]["index"], s["section"]["label"]), (1, "CTA"))

    def test_does_not_wrap_at_either_end(self):
        self.assertEqual(self.p.apply("back")["section"]["index"], 1)
        for _ in range(20):
            s = self.p.apply("next")
        self.assertTrue(s["at_end"])
        self.assertEqual((s["video"]["index"], s["section"]["label"]), (2, "CTA"))

    def test_repeat_counts_and_resets_on_move(self):
        self.p.apply("repeat")
        self.assertEqual(self.p.apply("repeat")["repeats"], 2)
        self.assertEqual(self.p.apply("next")["repeats"], 0)

    def test_first_returns_to_start_of_current_video(self):
        self.p.apply("next_video"); self.p.apply("next")
        s = self.p.apply("first")
        self.assertEqual((s["video"]["index"], s["section"]["index"]), (2, 1))

    def test_rejects_unknown_command_and_bad_data(self):
        with self.assertRaises(ValueError):
            self.p.apply("jump")
        with self.assertRaises(ValueError):
            Section("intro", "Intro", "x")
        with self.assertRaises(ValueError):
            Section("hook", "Hook 1", "   ")
        with self.assertRaises(ValueError):
            Shoot.from_dict({"client": "c", "date": "2027-01-01", "videos": []})


LONG = {"client": "demo", "date": "2027-01-12", "videos": [
    {"title": "One", "sections": [
        {"kind": "hook", "label": "Hook", "text": "Short."},
        {"kind": "body", "label": "Body", "text": "Uno.\nDos.\nTres.\nCuatro.\nCinco.\nSeis.\nSiete.\nOcho.\nNueve."},
        {"kind": "cta", "label": "CTA", "text": "Bye."}]},
    {"title": "Two", "sections": [{"kind": "hook", "label": "Hook", "text": "a b c d e f"}]},
]}


def where(s):
    return (s["video"]["index"], s["section"]["label"], s["page"]["index"], s["page"]["of"])


class PageTest(unittest.TestCase):
    def setUp(self):
        self.p = Prompter(Shoot.from_dict(LONG))

    def test_state_carries_the_current_page(self):
        s = Prompter(Shoot.load(SAMPLE)).state()
        self.assertEqual(s["page"], {"index": 1, "of": 1, "lines": [
            "This is the dish nobody", "orders, and it is the best", "one we make."]})

    def test_next_turns_pages_before_leaving_the_section(self):
        self.assertEqual(where(self.p.apply("next")), (1, "Body", 1, 2))
        s = self.p.apply("next")
        self.assertEqual(where(s), (1, "Body", 2, 2))
        self.assertEqual(s["page"]["lines"], ["Nueve."])
        self.assertEqual(where(self.p.apply("next")), (1, "CTA", 1, 1))

    def test_back_enters_the_previous_section_on_its_last_page(self):
        for _ in range(3):
            self.p.apply("next")
        self.assertEqual(where(self.p.apply("back")), (1, "Body", 2, 2))
        self.assertEqual(where(self.p.apply("back")), (1, "Body", 1, 2))
        self.assertEqual(where(self.p.apply("back")), (1, "Hook", 1, 1))

    def test_repeat_first_and_video_changes_enter_on_page_one(self):
        self.p.apply("next"); self.p.apply("next")
        s = self.p.apply("repeat")
        self.assertEqual((where(s), s["repeats"]), ((1, "Body", 1, 2), 1))
        self.assertEqual(self.p.apply("next")["repeats"], 1)  # a page turn keeps the repeat count
        self.assertEqual(where(self.p.apply("first")), (1, "Hook", 1, 1))
        self.p.apply("next"); self.p.apply("next")
        self.assertEqual(where(self.p.apply("next_video")), (2, "Hook", 1, 1))
        self.assertEqual(where(self.p.apply("prev_video")), (1, "Hook", 1, 1))

    def test_at_end_only_on_the_last_page_of_the_script(self):
        shoot = Shoot.from_dict(LONG)
        shoot.videos[1].sections[0].text = "aaaa bbbb"  # two one-line pages at 8 x 1
        p = Prompter(shoot, video=1, cols=8, rows=1)
        self.assertEqual((where(p.state()), p.state()["at_end"]), ((2, "Hook", 1, 2), False))
        s = p.apply("next")
        self.assertEqual((where(s), s["at_end"]), ((2, "Hook", 2, 2), True))
        self.assertEqual(where(p.apply("next")), (2, "Hook", 2, 2))  # no wrap

    def test_pages_hold_every_word_once_within_the_grid(self):
        text = " ".join(s["text"] for v in LONG["videos"] for s in v["sections"]) * 4
        for cols, rows in ((28, 8), (12, 2), (8, 1)):
            pages = paginate(text, cols, rows)
            self.assertTrue(all(1 <= len(pg) <= rows and pg[0] != "" for pg in pages))
            self.assertTrue(all(text_cols(line) <= cols for pg in pages for line in pg))
            self.assertEqual(" ".join(line for pg in pages for line in pg).split(), text.split())

    def test_pagination_preserves_combining_graphemes(self):
        word = "e\u0301" * 6  # six letters, each followed by a combining acute accent
        self.assertEqual(text_cols(word), 6)
        self.assertEqual(wrap_text(word, 4), ["e\u0301" * 4, "e\u0301" * 2])
        self.assertEqual(wrap_text("\u00bfQu\u00e9 pas\u00f3 aqu\u00ed? Se\u00f1or", 15), ["\u00bfQu\u00e9 pas\u00f3 aqu\u00ed?", "Se\u00f1or"])
        self.assertEqual(wrap_text("\u4f60\u597d\u4e16\u754c", 4), ["\u4f60\u597d", "\u4e16\u754c"])

    def test_rejects_a_grid_too_small_to_page(self):
        with self.assertRaises(ValueError):
            Prompter(Shoot.from_dict(LONG), cols=4)


if __name__ == "__main__":
    unittest.main()
