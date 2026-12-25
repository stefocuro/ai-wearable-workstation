import unittest
from pathlib import Path

from prompter import Prompter, Section, Shoot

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


if __name__ == "__main__":
    unittest.main()
