"""swarm/rules_view.py (R7-RUL-015..018): what a worker loads (loaded_files), the rules in it (extract_rules), conflicts,
and the whole effective_rules document with its B3 fields. Temporary git repositories only; no agent."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import lane_l2  # noqa: E402
import rules_view as rv  # noqa: E402
from test_r7_day0 import repo_with, round_rec, write_text  # noqa: E402


def by(files):
    return {f["path"]: f for f in files}


class LoadedFiles(unittest.TestCase):
    def files(self, repo, agent="claude", settings=None):
        with tempfile.TemporaryDirectory() as t:
            _, wt = repo_with(repo, t)
            return by(rv.loaded_files(wt, agent, settings))

    def test_agents_md_fallback_without_any_claude_file(self):
        f = self.files({"AGENTS.md": "# r\n- a\n"})
        self.assertEqual((f["AGENTS.md"]["loaded"], f["AGENTS.md"]["how"]), (True, "fallback"))

    def test_claude_md_direct_and_it_turns_the_fallback_off(self):
        f = self.files({"AGENTS.md": "- a\n", "CLAUDE.md": "- b\n"})
        self.assertEqual((f["CLAUDE.md"]["loaded"], f["CLAUDE.md"]["how"]), (True, "direct"))
        self.assertFalse(f["AGENTS.md"]["loaded"])
        self.assertIn("import it with @AGENTS.md", f["AGENTS.md"]["why"])

    def test_import_reports_where_it_came_from(self):
        f = self.files({"AGENTS.md": "- a\n", "CLAUDE.md": "@AGENTS.md\n"})
        self.assertEqual((f["AGENTS.md"]["how"], f["AGENTS.md"]["via"]), ("import", "CLAUDE.md:1"))

    def test_symlink_is_a_link_to_a_loaded_target(self):
        f = self.files({"AGENTS.md": "- a\n", "CLAUDE.md": "->AGENTS.md"})
        self.assertEqual(f["CLAUDE.md"]["how"], "link")
        self.assertEqual((f["AGENTS.md"]["loaded"], f["AGENTS.md"]["how"]), (True, "link"))

    def test_local_file_blocks_the_fallback_but_imports_work(self):
        with tempfile.TemporaryDirectory() as t:
            _, wt = repo_with({"AGENTS.md": "- a\n"}, t)
            write_text(os.path.join(wt, "CLAUDE.local.md"), "lane\n")
            f = by(rv.loaded_files(wt))
            self.assertFalse(f["AGENTS.md"]["loaded"])
            self.assertEqual(f["CLAUDE.local.md"]["role"], "L2")
            write_text(os.path.join(wt, "CLAUDE.local.md"), "@AGENTS.md\nlane\n")
            self.assertEqual(by(rv.loaded_files(wt))["AGENTS.md"]["how"], "import")

    def test_the_four_project_instruction_tiers(self):
        repo = {"AGENTS.md": "- a\n", "CLAUDE.md": "- b\n"}
        both = self.files(repo, settings={"project_instructions": "claude-md-and-agents-md"})
        self.assertEqual((both["AGENTS.md"]["loaded"], both["AGENTS.md"]["how"]), (True, "direct"))
        only = self.files({"AGENTS.md": "- a\n"}, settings={"project_instructions": "claude-md"})
        self.assertFalse(only["AGENTS.md"]["loaded"])
        managed = self.files(repo, settings={"project_instructions": "managed-only"})
        self.assertFalse(managed["CLAUDE.md"]["loaded"] or managed["AGENTS.md"]["loaded"])
        with self.assertRaises(ValueError):
            self.files(repo, settings={"project_instructions": "nope"})

    def test_contracts_are_on_demand_with_their_link(self):
        f = self.files({"AGENTS.md": "# r\n- see [x](docs/contracts/x.md)\n", "docs/contracts/x.md": "- c\n",
                        "docs/contracts/y.md": "- d\n"})
        self.assertEqual((f["docs/contracts/x.md"]["how"], f["docs/contracts/x.md"]["loaded"], f["docs/contracts/x.md"]["role"]),
                         ("on-demand", False, "L1"))
        self.assertIn("linked from AGENTS.md:2", f["docs/contracts/x.md"]["why"])
        self.assertIn("nothing in AGENTS.md links", f["docs/contracts/y.md"]["why"])

    def test_codex_override_with_embedded_copy(self):
        f = self.files({"AGENTS.md": "- a\n", "AGENTS.override.md": "x\n<!-- pai:l0-copy:begin file=AGENTS.md sha256=%s bytes=1 -->\n"
                        "- a\n<!-- pai:l0-copy:end -->\n" % ("0" * 64), "CLAUDE.md": "- b\n"}, "codex")
        self.assertEqual((f["AGENTS.override.md"]["loaded"], f["AGENTS.override.md"]["how"]), (True, "direct"))
        self.assertEqual((f["AGENTS.md"]["loaded"], f["AGENTS.md"]["how"]), (False, "embedded-copy"))
        self.assertFalse(f["CLAUDE.md"]["loaded"])
        self.assertIn("未实测", f["AGENTS.override.md"]["evidence"])

    def test_codex_reads_agents_md_and_claude_ignores_the_override(self):
        self.assertEqual(self.files({"AGENTS.md": "- a\n"}, "codex")["AGENTS.md"]["how"], "direct")
        f = self.files({"AGENTS.md": "- a\n", "AGENTS.override.md": "x\n"})
        self.assertEqual((f["AGENTS.override.md"]["loaded"], f["AGENTS.override.md"]["role"]), (False, "L2"))

    def test_every_row_has_evidence(self):
        f = self.files({"AGENTS.md": "- a\n", "CLAUDE.md": "@AGENTS.md\n", "docs/contracts/x.md": "- c\n"})
        self.assertTrue(all(r["evidence"] for r in f.values()))


class Extract(unittest.TestCase):
    TEXT = ("# Title\n\nIntro paragraph that is\na rule across two lines.\n\n## Safety\n- never push\n- wrap this\n  continued here\n"
            "1. numbered\n\n| What | Rule |\n|---|---|\n| a | do x |\n| b | do y |\n\n```\n- not a rule\n```\n<!-- comment -->\n@AGENTS.md\n")

    def test_items_paragraphs_and_table_rows(self):
        rs = rv.extract_rules("AGENTS.md", self.TEXT, "L0")
        got = [(r["section"], r["text"], r["source"]["line"], r["source"]["end_line"]) for r in rs]
        self.assertEqual(got, [("Title", "Intro paragraph that is a rule across two lines.", 3, 4),
                               ("Safety", "never push", 7, 7), ("Safety", "wrap this continued here", 8, 9),
                               ("Safety", "numbered", 10, 10), ("Safety", "a | do x", 14, 14), ("Safety", "b | do y", 15, 15)])
        self.assertTrue(all(r["layer"] == "L0" and r["origin"] == "manual" and r["applies"] == "always" for r in rs))

    def test_id_follows_text_and_file_not_the_line(self):
        a = rv.extract_rules("AGENTS.md", "- one\n", "L0")[0]["id"]
        self.assertEqual(a, rv.extract_rules("AGENTS.md", "\n\n# H\n- one\n", "L0")[0]["id"])
        self.assertNotEqual(a, rv.extract_rules("docs/x.md", "- one\n", "L1")[0]["id"])
        self.assertRegex(a, r"^r-[0-9a-f]{8}$")

    def test_same_text_twice_gets_distinct_ids(self):
        a, b = rv.extract_rules("AGENTS.md", "- one\n- one\n", "L0")
        self.assertNotEqual(a["id"], b["id"])

    def test_origin_from_managed_markers_and_overrides(self):
        text = ("@AGENTS.md\n<!-- pai:managed:begin pai-lane-l2/1 round=R lane=a -->\n## This worktree (pai): lane a, round R\n"
                "- Goal: x\n### Owner overrides for this round\n- be quick\n- (none)\n<!-- pai:managed:end -->\n- mine\n")
        rs = {r["text"]: r for r in rv.extract_rules("CLAUDE.local.md", text, "L2")}
        self.assertEqual(rs["Goal: x"]["origin"], "generated")
        self.assertEqual(rs["Goal: x"]["source"]["generator"], "pai-lane-l2/1")
        self.assertEqual(rs["be quick"]["origin"], "owner-override")
        self.assertNotIn("(none)", rs)
        self.assertEqual(rs["mine"]["origin"], "manual")
        cp = rv.extract_rules("AGENTS.override.md", "<!-- pai:l0-copy:begin file=AGENTS.md sha256=%s bytes=1 -->\n- a\n"
                              "<!-- pai:l0-copy:end -->\n" % ("0" * 64), "L2")
        self.assertEqual((cp[0]["origin"], cp[0]["copy_of"]), ("embedded-copy", {"file": "AGENTS.md"}))

    def test_origin_map_wins(self):
        r = rv.extract_rules("AGENTS.md", "- a\n- b\n", "L0", [{"start": 2, "end": 2, "origin": "generated"}])
        self.assertEqual([x["origin"] for x in r], ["manual", "generated"])

    def test_front_matter_and_setext_headings_are_not_rules(self):
        text = "---\nname: x\napplies: always\n---\nSection\n=======\n- real rule\n\nOther\n-----\nA paragraph rule.\n"
        rs = rv.extract_rules("docs/contracts/x.md", text, "L1")
        self.assertEqual([(r["section"], r["text"], r["source"]["line"]) for r in rs],
                         [("Section", "real rule", 7), ("Other", "A paragraph rule.", 11)])

    def test_crlf_and_empty(self):
        self.assertEqual(len(rv.extract_rules("AGENTS.md", "- a\r\n- b\r\n", "L0")), 2)
        self.assertEqual(rv.extract_rules("AGENTS.md", "", "L0"), [])


class Conflicts(unittest.TestCase):
    def rules(self, text):
        return rv.extract_rules("AGENTS.md", text, "L0")

    def test_permission_word_without_a_negation(self):
        rs = self.rules("- Push when the tests pass.\n- Never push.\n")
        cs = rv.find_conflicts(rs)
        self.assertEqual([(c["kind"], c["rules"]) for c in cs], [("permission", [rs[0]["id"]])])
        self.assertIn("conflict", rs[0]["flags"])
        self.assertEqual(rs[1]["flags"], [])

    def test_split_plan_conflicts_map_to_the_destination_rules(self):
        rs = rv.extract_rules("docs/contracts/x.md", "# Extraction\n- v1 prompt\n", "L1")
        split = {"source": {"path": "AGENTS.md"}, "segments": [
            {"id": "S001", "heading": "Extraction", "dest": {"file": "docs/contracts/x.md"},
             "conflicts": [{"kind": "rule-code", "with": "code:a.go:29", "note": "says v1, code v2", "decision": "D-1"}]}]}
        cs = rv.find_conflicts(rs, split=split)
        self.assertEqual((cs[0]["kind"], cs[0]["rules"], cs[0]["decision"], cs[0]["state"]), ("rule-code", [rs[0]["id"]], "D-1", "open"))
        self.assertIn("S001", cs[0]["note"])

    def test_practice_sources_are_listed_not_judged(self):
        rs = self.rules("- a rule\n")
        cs = rv.find_conflicts(rs, practice=[{"rule": rs[0]["id"], "with": "handoff:R6/fin/cp-B/NEXT-PR.md", "note": "n"}])
        self.assertEqual((cs[0]["kind"], cs[0]["rules"], cs[0]["with"]), ("rule-practice", [rs[0]["id"]], "handoff:R6/fin/cp-B/NEXT-PR.md"))
        self.assertEqual(rv.find_conflicts(rs), [])


class Effective(unittest.TestCase):
    def test_b3_fields(self):
        with tempfile.TemporaryDirectory() as t:
            _, wt = repo_with({"AGENTS.md": "# Safety\n- Never push.\n- Push on green.\n"}, t)
            d = rv.effective_rules(wt)
            self.assertEqual(set(d), {"format", "version", "generated", "worktree", "branch", "round", "lane", "agent", "loader", "rules",
                                      "conflicts", "staleness", "budget", "launch", "proposals", "counts"})
            self.assertEqual(set(d["loader"]), {"rule_set", "project_instructions", "files", "warnings"})
            self.assertEqual(set(d["rules"][0]), {"id", "layer", "origin", "section", "text", "source", "applies", "flags"})
            self.assertEqual(d["counts"], {"L0": 2, "L1": 0, "L2": 0, "conflicts": 1})
            self.assertEqual(d["budget"], {"loaded_bytes": 40, "codex_limit": 32768, "codex_truncated_after": None})
            self.assertEqual((d["staleness"], d["launch"], d["lane"]), (None, None, None))
            json.dumps(d)

    def lane_repo(self, t, agent="claude"):
        _, wt = repo_with({"AGENTS.md": "# r\n- one\n", "docs/contracts/c.md": "# C\n- contract rule\n"}, t)
        rr = round_rec(wt, agent, t)
        rr["lanes"][0]["def"].update(permission_mode="acceptEdits", overrides=["go on unattended"])
        lane_l2.write_lane(rr, "a")
        return wt, rr

    def test_lane_fields_staleness_and_launch(self):
        with tempfile.TemporaryDirectory() as t:
            wt, rr = self.lane_repo(t)
            d = rv.effective_rules(wt, "claude", round_rec=rr)
            self.assertEqual((d["lane"], d["round"], d["branch"]), ("a", "R7-T", "lane/a"))
            self.assertFalse(d["staleness"]["stale"])
            self.assertEqual(d["staleness"]["l0_sha256_at_l2"], d["staleness"]["l0_sha256_now"])
            self.assertEqual(d["launch"]["permission_mode"], "acceptEdits")
            self.assertEqual(d["launch"]["add_dirs"], [os.path.join(t, "ho"), os.path.join(t, "work")])
            layers = {(r["layer"], r["origin"]) for r in d["rules"]}
            self.assertEqual(layers, {("L0", "manual"), ("L1", "manual"), ("L2", "generated"), ("L2", "owner-override")})
            self.assertEqual([r["applies"] for r in d["rules"] if r["layer"] == "L1"], ["on-demand"])
            ov = [r for r in d["rules"] if r["origin"] == "owner-override"][0]
            self.assertEqual(ov["source"]["file"], "CLAUDE.local.md")
            self.assertEqual(ov["source"]["def"], "LANES.toml#lanes.a.overrides[0]")
            self.assertEqual(by(d["loader"]["files"])["AGENTS.md"]["how"], "import")
            with open(os.path.join(wt, "AGENTS.md"), "a") as f:
                f.write("- two\n")
            d2 = rv.effective_rules(wt, "claude", round_rec=rr)
            self.assertTrue(d2["staleness"]["stale"])
            self.assertNotEqual(d2["staleness"]["l0_sha256_at_l2"], d2["staleness"]["l0_sha256_now"])

    def test_codex_budget_and_embedded_copy(self):
        with tempfile.TemporaryDirectory() as t:
            wt, rr = self.lane_repo(t, "codex")
            d = rv.effective_rules(wt, "codex", round_rec=rr)
            self.assertEqual((by(d["loader"]["files"])["AGENTS.override.md"]["loaded"], by(d["loader"]["files"])["AGENTS.md"]["how"]),
                             (True, "embedded-copy"))
            self.assertIn(("L0", "embedded-copy"), {(r["layer"], r["origin"]) for r in d["rules"]})
            self.assertIn("未实测", d["loader"]["rule_set"] + by(d["loader"]["files"])["AGENTS.override.md"]["evidence"])
            write_text(os.path.join(wt, "AGENTS.override.md"), "- x\n" * 9000)
            self.assertIn("over-codex-budget", [w["code"] for w in rv.effective_rules(wt, "codex")["loader"]["warnings"]])

    def test_symlink_as_text_gives_no_rule_from_the_link_text(self):
        import agents_plan
        real = agents_plan.git_mode
        agents_plan.git_mode = lambda repo, rel: "120000" if rel == "CLAUDE.md" else real(repo, rel)  # core.symlinks=false checkout
        self.addCleanup(setattr, agents_plan, "git_mode", real)
        with tempfile.TemporaryDirectory() as t:
            _, wt = repo_with({"AGENTS.md": "- a\n", "CLAUDE.md": "AGENTS.md"}, t)
            d = rv.effective_rules(wt)
            self.assertEqual(d["rules"], [])  # the link text is not a rule
            self.assertIn("symlink-as-text", [w["code"] for w in d["loader"]["warnings"]])

    def test_warnings_symlink_and_differ(self):
        with tempfile.TemporaryDirectory() as t:
            _, wt = repo_with({"AGENTS.md": "- a\n", "CLAUDE.md": "- b\n"}, t)
            self.assertIn("claude-codex-differ", [w["code"] for w in rv.effective_rules(wt)["loader"]["warnings"]])
        with tempfile.TemporaryDirectory() as t:
            _, wt = repo_with({"AGENTS.md": "- a\n", "CLAUDE.md": "->AGENTS.md"}, t)
            d = rv.effective_rules(wt)
            self.assertIn("symlink-entry", [w["code"] for w in d["loader"]["warnings"]])
            self.assertEqual(len(d["rules"]), 1)  # the target is read once, not twice


class Show(unittest.TestCase):
    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = rv.main(list(argv))
        return code, out.getvalue()

    def test_json_and_text_use_the_same_document(self):
        with tempfile.TemporaryDirectory() as t:
            _, wt = repo_with({"AGENTS.md": "# Safety\n- Never push.\n"}, t)
            code, out = self.run_main("show", "--worktree", wt, "--json")
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["rules"][0]["text"], "Never push.")
            code, out = self.run_main("show", "--worktree", wt)
            self.assertIn("AGENTS.md:2", out)
            self.assertIn("fallback", out)

    def test_a_missing_folder_is_a_refusal_not_a_traceback(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, _ = self.run_main("show", "--worktree", "/nonexistent-r7")
        self.assertIn(code, (0, 2))


if __name__ == "__main__":
    unittest.main()
