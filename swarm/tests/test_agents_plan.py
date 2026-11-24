"""`pai agents plan` (R7-AGT): the revised pai-agents-split/1 schema and the heading-based plan.
Standalone: temporary directories and git repositories only, no network, no agent, no JEV.

The FLH field-test sample is not part of this repository. Tests that need it read PAI_AGT_FLH_SAMPLE
(a directory holding handoff/, source/, split/) and are skipped when it is not set or not there."""
import contextlib
import copy
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(HERE))
import agents_plan  # noqa: E402

EXAMPLE = os.path.join(REPO, "examples", "agents-split", "b1")
SCHEMA = os.path.join(REPO, "docs", "agents-split.schema.json")
FLH = os.environ.get("PAI_AGT_FLH_SAMPLE", "")


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def write_repo(tmp, text, name="AGENTS.md", git=False):
    os.makedirs(tmp, exist_ok=True)
    with open(os.path.join(tmp, name), "w", encoding="utf-8", newline="") as f:
        f.write(text)
    if git:
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
                   GIT_COMMITTER_EMAIL="t@example.invalid")
        subprocess.run(["git", "init", "-q", "-b", "main", tmp], check=True)
        subprocess.run(["git", "-C", tmp, "add", "-A"], check=True, env=env)
        subprocess.run(["git", "-C", tmp, "commit", "-qm", "init"], check=True, env=env)
    return tmp


def errors(plan, src):
    return [m for lv, m in agents_plan.check(plan, src) if lv == "ERROR"]


class Schema(unittest.TestCase):              # R7-AGT-007
    @classmethod
    def setUpClass(cls):
        cls.schema = json.loads(read(SCHEMA))
        cls.plan = json.loads(read(os.path.join(EXAMPLE, "AGENTS-SPLIT.json")))

    def comments(self, node=None):
        node = self.schema if node is None else node
        out = []
        if isinstance(node, dict):
            if isinstance(node.get("$comment"), str):
                out.append(node["$comment"])
            for v in node.values():
                out += self.comments(v)
        elif isinstance(node, list):
            for v in node:
                out += self.comments(v)
        return out

    def test_still_version_1(self):
        self.assertEqual(self.schema["$id"], "pai-agents-split/1")
        self.assertEqual(self.schema["properties"]["version"], {"const": 1})

    def test_every_adopted_revision_is_marked(self):
        text = " ".join(self.comments())
        for n in range(1, 13):
            if n in (5,):        # N5 is a check rule, documented in docs/AGENTS-PLAN.md, no field
                continue
            self.assertIn("rev N%d" % n, text, "N%d has no field marked in the schema" % n)

    def test_b1_example_is_valid_and_checks_clean(self):
        self.assertEqual(agents_plan.schema_problems(self.plan, self.schema), [])
        self.assertEqual(agents_plan.check(self.plan, read(os.path.join(EXAMPLE, "AGENTS.source.md"))), [])

    def test_revision_fields_are_accepted(self):
        p = copy.deepcopy(self.plan)
        p["segments"][0]["copies"] = [{"file": "docs/contracts/speaking.md", "order": 0.5, "new_text": "# Project rules\n"}]
        p["segments"][4]["mentions_l0"] = ["The extractor never writes to the entries table."]
        p["segments"][5]["dest"]["after"] = "S005"
        p["inserts"] = [{"id": "I001", "file": "docs/contracts/extraction.md", "order": 0, "text": "# Extraction\n",
                         "reason": "contract header"}]
        p["index"] = {"file": "AGENTS.md", "anchor": "## Contracts", "form": "table", "columns": ["Contract", "Paths"],
                      "catch_all": "| other | ask |", "after": "S003"}
        p["dests"][1].update(triggers=["/extractions", "EXTRACTOR_*"],
                             link={"form": "table-row", "cells": {"Contract": "extraction", "Paths": "internal/extractor/"}})
        p["budget"]["exception"] = {"reason": "general rules alone exceed 250 lines", "decision": None}
        p["rendered_allowlist"] = {"old": ["## Speaking"], "new": [], "merged": []}
        p["outputs"]["constitution"] = {"source_lines": 10, "rendered_lines": 13, "rendered_bytes": 400}
        self.assertEqual(agents_plan.schema_problems(p, self.schema), [])

    def test_backticked_path_is_refused_n6(self):
        p = copy.deepcopy(self.plan)
        p["dests"][1]["paths"] = ["`internal/extractor/`"]
        probs = agents_plan.schema_problems(p, self.schema)
        self.assertEqual(len(probs), 1)
        self.assertIn("dests[1].paths[0]", probs[0])

    def test_unknown_top_level_field_and_bad_insert_are_refused(self):
        p = copy.deepcopy(self.plan)
        p["insertz"] = []
        p["inserts"] = [{"id": "X1", "file": "AGENTS.md", "text": "x"}]
        probs = " ".join(agents_plan.schema_problems(p, self.schema))
        self.assertIn("unknown field insertz", probs)
        self.assertIn("missing reason", probs)
        self.assertIn("'X1' does not match", probs)

    def test_line_map_definition(self):
        lm = {"format": "pai-agents-line-map", "version": 1, "source": {"path": "AGENTS.md", "sha256": "0" * 64},
              "ranges": [{"segment": "S001", "src": [1, 2], "dest": "AGENTS.md", "dest_lines": [1, 2], "transform": "verbatim"},
                         {"segment": None, "src": None, "dest": "AGENTS.md", "dest_lines": [9, 9],
                          "transform": "generated-link", "for": "docs/contracts/x.md"}],
              "lines": [[1, "AGENTS.md", 1], [2, "AGENTS.md", 2]]}
        d = self.schema["$defs"]["line_map"]
        self.assertEqual(agents_plan.schema_problems(lm, d, self.schema), [])
        lm["ranges"][0]["transform"] = "moved"
        self.assertEqual(len(agents_plan.schema_problems(lm, d, self.schema)), 1)

    @unittest.skipUnless(FLH and os.path.isdir(FLH), "PAI_AGT_FLH_SAMPLE not set: the FLH sample is not in this repository")
    def test_flh_sample_only_misses_n6(self):
        p = json.loads(read(os.path.join(FLH, "handoff", "AGENTS-SPLIT.json")))
        probs = agents_plan.schema_problems(p, self.schema)
        self.assertTrue(probs and all("paths" in m and "does not match" in m for m in probs), probs)
        self.assertEqual(errors(p, read(os.path.join(FLH, "source", "AGENTS.md"))), [])


class HeadingPlan(unittest.TestCase):         # R7-AGT-001
    SRC = ("# Rules\n\nIntro line.\n\n## Safety\n- never push\n\n## Extraction\n- v1 prompts\n\n"
           "### Extractor tests\n- run go test\n\n```\n## not a heading\n```\n")

    def make(self, text, git=False, **kw):
        t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, t, True)
        write_repo(t, text, git=git)
        return t, agents_plan.plan(t, now="2026-11-23T00:00:00Z", **kw)

    def test_split_at_each_heading_and_contiguous(self):
        t, p = self.make(self.SRC, git=True)
        self.assertEqual([g["lines"] for g in p["segments"]], [[1, 4], [5, 7], [8, 10], [11, 16]])
        self.assertEqual([g["heading"] for g in p["segments"]], ["Rules", "Safety", "Extraction", "Extractor tests"])
        self.assertEqual(errors(p, self.SRC), [])
        self.assertEqual(agents_plan.check(p, self.SRC), [])

    def test_fenced_heading_is_not_a_heading(self):
        hs = agents_plan.headings(agents_plan.lines_of(self.SRC))
        self.assertNotIn("not a heading", [h[2] for h in hs])

    def test_default_layer_by_level_with_reason(self):
        _, p = self.make(self.SRC)
        self.assertEqual([g["layer"] for g in p["segments"]], ["constitution", "constitution", "constitution", "contract"])
        for g in p["segments"]:
            self.assertIn("按标题，待人改", g["reason"])
        c = [d for d in p["dests"] if d["layer"] == "contract"]
        self.assertEqual([d["file"] for d in c], ["docs/contracts/extractor-tests.md"])
        self.assertEqual(c[0]["referenced_from"], "AGENTS.md:## Contracts")

    def test_preamble_and_block_labels(self):
        src = "Preamble without heading.\n\n## Features\n\nReview Today (private workbench):\n- a\n- b\n\nNot a label: has text after\n"
        _, p = self.make(src)
        self.assertEqual([g["lines"][0] for g in p["segments"]], [1, 3, 5])
        self.assertIsNone(p["segments"][0]["heading"])
        self.assertEqual(p["segments"][2]["layer"], "contract")
        self.assertEqual(p["segments"][2]["dest"]["file"], "docs/contracts/review-today-private-workbench.md")
        self.assertEqual(errors(p, src), [])

    def test_local_path_never_defaults_into_constitution(self):
        src = "# R\n\n## Notes\nsee /home/someone/notes.md\n\n## Rules\n- a\n"
        _, p = self.make(src)
        g = p["segments"][1]
        self.assertEqual((g["layer"], g["kind"]), ("delete", "environment"))
        self.assertEqual(errors(p, src), [])

    def test_crlf_source(self):
        src = "# R\r\n\r\n## A\r\n- a\r\n\r\n## B\r\n- b\r\n"
        _, p = self.make(src)
        self.assertEqual(len(p["segments"]), 3)
        self.assertEqual(errors(p, src), [])

    def test_plan_is_schema_valid(self):
        _, p = self.make(self.SRC, git=True)
        self.assertEqual(agents_plan.schema_problems(p), [])

    def test_whole_file_plan_kept_for_comparison(self):
        t, _ = self.make(self.SRC)
        p = agents_plan.whole_file_plan(t)
        self.assertEqual(len(p["segments"]), 1)
        self.assertEqual(errors(p, self.SRC), [])


class CommandLine(unittest.TestCase):         # R7-AGT-001 (the `pai agents plan` entry point)
    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = agents_plan.main(argv)
        return rc, out.getvalue(), err.getvalue()

    def test_plan_then_check_then_view(self):
        with tempfile.TemporaryDirectory() as t:
            write_repo(t, HeadingPlan.SRC)
            pj = os.path.join(t, "AGENTS-SPLIT.json")
            rc, out, _ = self.run_main(["plan", t, "--out", pj])
            self.assertEqual(rc, 0, out)
            self.assertIn("4 segment(s)", out)
            rc, out, _ = self.run_main(["--check", pj, os.path.join(t, "AGENTS.md"), "--schema"])
            self.assertEqual((rc, out.strip().splitlines()[-1]), (0, "0 error(s), 0 warning(s)"))
            rc, out, _ = self.run_main(["--view", pj])
            self.assertIn("| S004 | 11-16 | contract/rule |", out)

    def test_day0_verbs_still_work(self):
        rc, out, _ = self.run_main(["check", os.path.join(EXAMPLE, "AGENTS-SPLIT.json"), os.path.join(EXAMPLE, "AGENTS.source.md")])
        self.assertEqual(rc, 0, out)

    def test_block_b_flags_say_so(self):
        for flag in ("--refs", "--routing"):
            rc, _, err = self.run_main([flag])
            self.assertEqual(rc, 2)
            self.assertIn("Block B", err)

    def test_missing_source(self):
        with tempfile.TemporaryDirectory() as t:
            rc, _, err = self.run_main([t])
            self.assertEqual(rc, 1)
            self.assertIn("no AGENTS.md", err)


class Render(unittest.TestCase):              # R7-AGT-006 needs: inserts, copies, index, `after`; day-0 output unchanged
    SRC = "# P\n\n## Safety\n- never push\n\n## Notes\nsee /srv/x\n\n## Handoff\n- seal it\n\n## Lane\n- goal\n"

    def plan(self):
        src = agents_plan.lines_of(self.SRC)
        seg = lambda i, a, b, **kw: dict(id="S%03d" % i, lines=[a, b], sha256=agents_plan.sha(agents_plan.seg_text(src, a, b)), **kw)
        return {"format": "pai-agents-split", "version": 1, "generated_by": "hand", "created": "2026-11-23T00:00:00Z",
                "source": {"path": "AGENTS.md", "sha256": agents_plan.sha(self.SRC), "lines": len(src)}, "entry": {"files": []},
                "segments": [seg(1, 1, 5, layer="constitution", dest={"file": "AGENTS.md", "order": 1}),
                             seg(2, 6, 8, layer="delete", kind="environment", reason="local path"),
                             seg(3, 9, 11, layer="contract", dest={"file": "docs/contracts/h.md", "order": 1},
                                 copies=[{"file": "docs/contracts/i.md", "new_text": "## Handoff\n"}]),
                             seg(4, 12, 13, layer="lane", dest={"file": "@L2:a", "key": "goal_and_scope"})],
                "inserts": [{"id": "I001", "file": "AGENTS.md", "order": 5, "text": "## Contracts\n\n", "reason": "intro"},
                            {"id": "I002", "file": "docs/contracts/h.md", "order": 0, "text": "# H\n\n", "reason": "header"}],
                "index": {"file": "AGENTS.md", "after": "I001", "form": "bullet"},
                "dests": [{"file": "AGENTS.md", "layer": "constitution"},
                          {"file": "docs/contracts/h.md", "layer": "contract", "title": "H", "paths": ["pai/handoff.py"],
                           "referenced_from": "AGENTS.md:## Contracts"},
                          {"file": "docs/contracts/i.md", "layer": "contract", "title": "I", "paths": ["x/**"],
                           "referenced_from": "AGENTS.md:## Contracts"}]}

    def test_inserts_index_copies_lane_delete(self):
        p = self.plan()
        self.assertEqual(agents_plan.check(p, self.SRC), [])
        self.assertEqual(agents_plan.schema_problems(p), [])
        files, lmap = agents_plan.render(p, self.SRC)
        self.assertEqual(files["AGENTS.md"], "# P\n\n## Safety\n- never push\n\n## Contracts\n\n"
                         "- H: read `docs/contracts/h.md` before changing `pai/handoff.py`.\n"
                         "- I: read `docs/contracts/i.md` before changing `x/**`.\n")
        self.assertEqual(files["docs/contracts/h.md"], "# H\n\n## Handoff\n- seal it\n\n")
        self.assertEqual(files["docs/contracts/i.md"], "## Handoff\n")
        self.assertEqual(files["@L2:a"], "## Lane\n- goal\n")
        self.assertNotIn("/srv/x", "".join(files.values()))
        self.assertEqual(sorted(set(r["transform"] for r in lmap)), ["copy", "generated-link", "insert", "verbatim"])

    def test_table_index_with_catch_all(self):
        p = self.plan()
        p["index"] = {"file": "AGENTS.md", "after": "I001", "form": "table", "columns": ["Contract", "Paths"],
                      "catch_all": "| (none fits) | ask the owner |"}
        p["dests"][1]["link"] = {"form": "table-row", "cells": {"Contract": "h.md", "Paths": "pai/handoff.py"}}
        files, _ = agents_plan.render(p, self.SRC)
        self.assertIn("| Contract | Paths |\n|---|---|\n| h.md | pai/handoff.py |\n|  |  |\n| (none fits) | ask the owner |",
                      files["AGENTS.md"])

    def test_day0_render_unchanged_for_b1(self):
        plan = json.loads(read(os.path.join(EXAMPLE, "AGENTS-SPLIT.json")))
        files, lmap = agents_plan.render(plan, read(os.path.join(EXAMPLE, "AGENTS.source.md")))
        self.assertEqual(files["AGENTS.md"].splitlines()[-4:], [
            "## Contracts", "",
            "- Extraction contract: read `docs/contracts/extraction.md` before changing `internal/extractor/`.",
            "- Speaking contract: read `docs/contracts/speaking.md` before changing `tools/speaking/`."])
        self.assertEqual(len(files["AGENTS.md"].splitlines()), 14)   # B1 doc says 13; its rendered file has 14
        self.assertEqual([r["transform"] for r in lmap].count("generated-link"), 2)

    def test_edited_segment_is_linted_by_its_new_text(self):
        p = self.plan()
        src = self.SRC.replace("- never push", "- never push (R6-PRM-002)")
        sl = agents_plan.lines_of(src)
        p["source"]["sha256"] = agents_plan.sha(src)
        for g in p["segments"]:
            g["sha256"] = agents_plan.sha(agents_plan.seg_text(sl, *g["lines"]))
        self.assertTrue(any(lv == "WARN" and "R6-PRM-002" in m for lv, m in agents_plan.check(p, src)))
        p["segments"][0].update(transform="edited", new_text="# P\n\n## Safety\n- never push\n\n")
        self.assertEqual(agents_plan.check(p, src), [])


if __name__ == "__main__":
    unittest.main()
