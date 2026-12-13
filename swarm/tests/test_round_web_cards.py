"""pai round web on a phone (PAIR26 webcards): below 640 px wide each row of the tables is a card, the headless state is said
in plain words from round_wait.hl_state, and nothing in the page's protections changes."""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import round_wait  # noqa: E402
import test_round_web_headless as base  # noqa: E402

STATIC = os.path.join(os.path.dirname(HERE), "mdserver", "static")


def static(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


class HlState(base.Fixture):
    def headless_lane(self, events, done):
        a = self.r["lanes"][0]
        a["headless"] = {"runs": 1, "usd": 0.5, "unknown_cost_runs": 0, "last_exit": 0}
        a["events"] = events
        if done:
            open(os.path.join(a["handoff_dir"], "DONE"), "w").close()
        self.write()
        return self.lane()["headless"]

    def test_done_lane(self):
        h = self.headless_lane([base.ev()], True)
        self.assertEqual(h["hl"], "done")

    def test_ended_without_done_is_its_own_state(self):
        h = self.headless_lane([base.ev()], False)
        self.assertEqual(h["hl"], "no-done")

    def test_failed_and_login(self):
        self.assertEqual(self.headless_lane([base.ev(exit=1)], False)["hl"], "failed")
        self.assertEqual(self.headless_lane([base.ev(exit=1, reason={"text": "x", "login": True})], False)["hl"], "login")

    def test_it_is_round_wait_hl_state_not_a_second_judgment(self):
        a = self.r["lanes"][0]
        for events, done in (([base.ev()], True), ([base.ev()], False), ([base.ev(exit=2)], False),
                             ([{"kind": "headless-start", "at": "2026-12-13T00:00:00Z"}], False)):
            h = self.headless_lane(events, done)
            self.assertEqual(h["hl"], round_wait.hl_state(round_wait_lane(self, a))["state"])


def round_wait_lane(test, ln):
    return base.round_web.clean_lane(ln)


class Page(unittest.TestCase):
    def test_cards_below_640_use_the_column_names(self):
        css = static("round.css")
        self.assertIn("@media (max-width: 640px)", css)
        self.assertIn("attr(data-label)", css)
        self.assertIn("display: flex", css.split("@media (max-width: 640px)")[1])

    def test_old_760_rules_stay(self):
        self.assertIn("@media (max-width: 760px)", static("round.css"))

    def test_every_cell_carries_its_column_name_and_long_text_folds(self):
        js = static("round.js")
        self.assertIn("data-label", js)
        self.assertIn("createElement(\"details\")", js)
        self.assertIn("createElement(\"summary\")", js)
        self.assertIn("matchMedia", js)  # wide: open and unchanged, narrow: closed

    def test_plain_words_for_the_state(self):
        js = static("round.js")
        self.assertIn("已交", js)
        self.assertIn("没有 DONE", js)
        self.assertIn(".hl", js)

    def test_tables_keep_their_roles_when_cards_replace_the_layout(self):
        html = static("round.html")
        self.assertEqual(html.count('role="table"'), 3)
        self.assertIn("setAttribute(\"role\", \"row\")", static("round.js"))
        self.assertIn("setAttribute(\"role\", \"cell\")", static("round.js"))

    def test_dark_and_light(self):
        css = static("round.css")
        self.assertIn("@media (prefers-color-scheme: dark)", css)
        self.assertIn("focus-visible", css)

    def test_nothing_external(self):
        for name in ("round.html", "round.css", "round.js"):
            text = static(name)
            for bad in ("http://", "https://", "@import", "url(", "innerHTML", "<style", "onclick"):
                self.assertNotIn(bad, text, name)
        self.assertEqual(static("round.html").count("<script"), 1)


if __name__ == "__main__":
    unittest.main()
