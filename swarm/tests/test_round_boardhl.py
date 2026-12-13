"""PAIR23 boardhl: BOARD.md and the vault notes (`pai round status --board --write-vault`) in a round with headless lanes.
Disposable repositories and a synthetic round in a temporary vault only.

BHL_DUMP=DIR copies the pages the fixture round writes into DIR (the evidence); without it the tests only assert."""
import glob
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_round_hlreport import Headless, LANES  # noqa: E402,F401
from test_round_new import RoundFixture, needs_git, rnd  # noqa: E402

GOLD = os.path.join(HERE, "golden_boardhl")  # the legacy round's pages as the code wrote them before this change
BOARD = os.path.join("Agent Inbox", "R9-TEST", "BOARD.md")
NOTES = os.path.join("PAI", "rounds", "R9-TEST")


def pages(vault, r):
    """{relative path: text} of the board and of every note `status --board --write-vault` writes for the round."""
    out = {}
    paths = [os.path.join(r["state_dir"], "BOARD.md")] + sorted(glob.glob(os.path.join(vault, "PAI", "**", "*.md"), recursive=True))
    for p in paths:
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                out[os.path.relpath(p, vault)] = f.read()
    return out


def normal(text, tmp):
    """Hide what differs from run to run: the time, the random base commit, the temporary folder, the sha of the page."""
    text = text.replace(tmp + "/vault/", "TMP/vault/")
    text = re.sub(r"\b[0-9a-f]{40}\b", "BASE40", text)
    text = re.sub(r"`[0-9a-f]{12}`", "`BASE12`", text)
    text = re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", "NOW", text)
    text = re.sub(r'(pai_sha256: )"[0-9a-f]{64}"', r"\1SHA", text)
    return re.sub(r"[^\"` ]*/pai-round-\w+/vault/", "TMP/vault/", text)


class Pages:
    def write_pages(self):
        code, out, err = self.run_round("status", "--board", "--write-vault", self.file)
        self.assertIn(code, (0, 1), out + err)
        got = pages(self.vault, rnd.load_round(self.file))
        d = os.environ.get("BHL_DUMP")
        if d:
            for rel, text in got.items():
                p = os.path.join(d, type(self).__name__, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w", encoding="utf-8") as f:
                    f.write(text)
        return got

    def fm(self, text):
        """The front matter of a page as {key: raw value text}."""
        return dict(re.findall(r"^(\w+): (.*)$", text.split("\n---\n")[0], re.M))


class HeadlessPages(Pages, Headless):
    """Seven headless lanes: the board and the notes say what `pai round brief` says (round_wait.hl_state), never `no-window`."""

    def setUp(self):
        super().setUp()
        self.hold_running_lane()

    def test_board_names_each_state_and_never_no_window(self):
        board = self.write_pages()[BOARD]
        self.assertNotIn("no-window", board)
        for lane, word in (("okdone", "无头：已交（有 DONE）"), ("nodone", "无头：跑完，没有 DONE"), ("failed", "无头：失败"),
                           ("login", "无头：登录失效"), ("running", "无头：正在跑"), ("never", "无头：没启动")):
            self.assertRegex(board, r"(?m)^\| %s \|.*\| r9:%s \| %s \|" % (lane, lane, re.escape(word)))
        self.assertIn("累计花费 1.8750 USD，另有 1 次运行花费未知，不在内（`pai round budget` 同一个数）；正在跑的那次还没算进去", board)
        self.assertIn("- login：无头：登录失效，退出码 1，花费未知", board)
        self.assertIn("- running：无头：正在跑；上一次运行：退出码 0，花费 0.2500 USD", board)
        self.assertIn("### 待回答的决策（0）", board)

    def test_board_total_is_the_budget_total(self):
        import round_collect
        total, unknown = round_collect.round_total(rnd.load_round(self.file), {})
        got = self.write_pages()
        self.assertEqual((total, unknown), (1.875, 1))
        for page in (BOARD, os.path.join(NOTES, "ROUND.md")):
            self.assertIn("累计花费 %.4f USD" % total, got[page])

    def test_lane_notes_keep_their_fields_and_add_the_headless_ones(self):
        got = self.write_pages()
        for lane in LANES:
            text = got[os.path.join(NOTES, lane + ".md")]
            fm = self.fm(text)
            self.assertEqual(fm["status"], '"no-window"')  # an existing value is not changed
            for k in ("lane", "dialog", "queued", "current_id", "last_cp", "totals", "blockers", "needs_owner", "needs_owner_why",
                      "round", "project", "branch", "worktree_state", "updated", "pai_sha256", "pai_managed"):
                self.assertIn(k, fm, (lane, k))
            self.assertNotIn("（no tmux window", text)
            self.assertIn("没有 tmux 窗口是无头运行的常态，不是故障", text)
        f = lambda n: self.fm(got[os.path.join(NOTES, n + ".md")])  # noqa: E731
        self.assertEqual((f("okdone")["headless_state"], f("okdone")["headless_done"], f("okdone")["headless_cost_usd"]),
                         ('"done"', "true", "0.5"))
        self.assertEqual((f("nodone")["headless_state"], f("nodone")["headless_done"]), ('"no-done"', "false"))
        self.assertEqual((f("failed")["headless_state"], f("failed")["headless_exit"]), ('"failed"', "1"))
        self.assertEqual((f("login")["headless_state"], f("login")["headless_cost_usd"]), ('"login"', "null"))
        self.assertEqual(f("running")["headless_state"], '"running"')
        self.assertEqual((f("never")["headless_state"], f("never")["headless_exit"]), ('"never"', "null"))
        self.assertIn("| 无头运行 | 退出码 1；上一次花费未知；共 1 次运行，0.0000 USD；没有 DONE；登录失效：Invalid API key |",
                      got[os.path.join(NOTES, "login.md")])

    def test_every_key_of_a_headless_lane_note_is_in_the_schema(self):
        sys.path.insert(0, os.path.join(HERE, "..", ".."))
        self.addCleanup(sys.path.pop, 0)
        from pai import vault
        got = self.write_pages()
        for lane in LANES:
            self.assertEqual(set(self.fm(got[os.path.join(NOTES, lane + ".md")])) - vault.known_fields("lane"), set(), lane)

    def test_only_the_expired_sign_in_needs_the_owner(self):
        got = self.write_pages()
        self.assertEqual(self.fm(got[os.path.join(NOTES, "ROUND.md")])["needs_owner"], "1")
        self.assertIn("无头：登录失效 | claude sign-in expired (Invalid API key)", got[os.path.join("PAI", "Home.md")])
        self.assertEqual(self.fm(got[os.path.join(NOTES, "failed.md")])["needs_owner"], "false")

    def test_the_round_note_is_plain_markdown(self):
        text = self.write_pages()[os.path.join(NOTES, "ROUND.md")]
        self.assertIn("| 无头：失败 |", text)
        self.assertIn("## 无头 lane（7）", text)
        self.assertNotIn("```", text)

    def test_two_writes_are_byte_identical_apart_from_the_time(self):
        first = self.write_pages()
        again = self.write_pages()
        self.assertEqual(sorted(first), sorted(again))
        for k in first:
            self.assertEqual(normal(first[k], self.tmp), normal(again[k], self.tmp), k)


@needs_git
class LegacyPages(Pages, RoundFixture):
    """A round without a headless lane writes the same pages as before, word for word."""

    def test_pages_equal_the_ones_written_before_the_change(self):
        os.environ["PAI_ROUND_TMUX_SOCKET"] = os.path.join(self.tmp, "no-tmux-here")
        self.addCleanup(os.environ.pop, "PAI_ROUND_TMUX_SOCKET", None)
        self.assertEqual(self.new("--lane", "alpha", "--lane", "beta")[0], 0)
        self.file = os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json")
        got = self.write_pages()
        # the golden folder says Agent-Inbox: a space in a path does not survive in a patch header
        want = sorted(os.path.relpath(os.path.join(d, f), GOLD).replace("Agent-Inbox", "Agent Inbox")
                      for d, _, fs in os.walk(GOLD) for f in fs)
        self.assertEqual(sorted(got), want)
        for rel in want:
            with open(os.path.join(GOLD, rel.replace("Agent Inbox", "Agent-Inbox")), encoding="utf-8") as f:
                self.assertEqual(normal(got[rel], self.tmp), f.read(), rel)
        for text in got.values():
            text = normal(text, self.tmp)  # the folder the test runs in may have any name
            self.assertNotIn("无头", text)
            self.assertNotIn("headless", text)


if __name__ == "__main__":
    unittest.main()
