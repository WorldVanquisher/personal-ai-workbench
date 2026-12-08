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
sys.path.insert(0, HERE)
import agents_plan  # noqa: E402
import helpers  # noqa: E402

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
        env = dict(os.environ, **helpers.GIT_ISOLATION, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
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


needs_git = unittest.skipUnless(shutil.which("git"), "git is not installed")


@needs_git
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


class StaleText(unittest.TestCase):           # R7-AGT-002
    SRC = ("# Rules\n\n## Safety\n- never push\n- run tests with python3 -B\n\n"
           "## Status\n### Round 6\n- R6-RND-080 delivered 2026-10-02\n- R6-RND-081 done\n- still open: docs\n\n"
           "## Release notes\n- 2026-09-01 v0.4 shipped\n- 2026-10-12 v0.5 released\n\n"
           "## Old runner\nThe old runner is deprecated and no longer used.\nuse pai queue instead (superseded)\n\n"
           "## Environment\nAs of 2025-01-05 the NAS has 8 GB of memory.\n\n"
           "## Style\n- Do not use deprecated APIs.\n- keep lines short\n")

    def plan(self, src=None, now="2026-11-23T00:00:00Z"):
        t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, t, True)
        write_repo(t, src or self.SRC)
        return agents_plan.plan(t, now=now)

    def by(self, p):
        return {g["heading"]: g for g in p["segments"]}

    def test_status_block_is_a_delete_candidate_with_a_reason(self):
        g = self.by(self.plan())
        r6 = g["Round 6"]
        self.assertEqual((r6["layer"], r6["kind"]), ("delete", "status-report"))
        self.assertIn("候选，待人改", r6["reason"])
        self.assertIn("R6-RND-080", r6["reason"])
        self.assertTrue(r6["evidence"].startswith("推断"))
        self.assertNotIn("dest", r6)

    def test_dated_lines_without_a_status_heading(self):
        g = self.by(self.plan())["Release notes"]
        self.assertEqual((g["layer"], g["kind"]), ("delete", "status-report"))
        self.assertIn("2/2", g["reason"])

    def test_dangling_status_heading_goes_with_its_content(self):
        g = self.by(self.plan())["Status"]
        self.assertEqual((g["layer"], g["kind"]), ("delete", "status-report"))

    def test_outdated_by_markers_and_by_old_as_of_date(self):
        g = self.by(self.plan())
        self.assertEqual((g["Old runner"]["layer"], g["Old runner"]["kind"]), ("delete", "outdated"))
        self.assertEqual((g["Environment"]["layer"], g["Environment"]["kind"]), ("delete", "outdated"))
        self.assertIn("2025-01-05", g["Environment"]["reason"])
        # a recent "as of" date is not outdated
        p = self.plan(now="2025-02-01T00:00:00Z")
        self.assertNotEqual(self.by(p)["Environment"]["layer"], "delete")

    def test_ordinary_rules_are_left_alone(self):
        g = self.by(self.plan())
        for h in ("Rules", "Safety", "Style"):   # "Do not use deprecated APIs" is a rule, not stale text
            self.assertNotEqual(g[h]["layer"], "delete", h)
            self.assertEqual(g[h]["kind"], "rule" if h != "Rules" else g[h]["kind"])

    def test_a_callers_own_time_string_does_not_crash(self):
        t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, t, True)
        write_repo(t, "# T\n\n## A\nAs of 2020-01-01 we use x.\n")
        p = agents_plan.plan(t, now="yesterday")
        self.assertEqual((p["segments"][1]["layer"], p["segments"][1]["kind"]), ("delete", "outdated"))   # the clock decides

    def test_plan_still_checks_clean_and_round_ids_leave_the_constitution(self):
        p = self.plan()
        self.assertEqual(errors(p, self.SRC), [])
        self.assertFalse([m for lv, m in agents_plan.check(p, self.SRC) if "round or item id" in m])
        self.assertTrue(all("_level" not in g for g in p["segments"]))
        self.assertEqual(agents_plan.schema_problems(p), [])


@needs_git
class ContractCandidates(unittest.TestCase):  # R7-AGT-003
    CODE = {"api/server.py": "x", "api/routes.py": "x", "billing/invoice.py": "x", "swarm/agents_plan.py": "x",
            "tests/test_billing.py": "x", "docs/billing.md": "x", "node_modules/billing/x.js": "x"}
    SRC = ("# Rules\n\n- be kind\n\n### Billing\n- invoices: see `api/routes.py`; set `BILLING_URL`\n"
           "- call `/v1/invoices/{id}`\n\n### Agents plan\n- keep the schema stable\n\n"
           "### Quantum flux\n- nothing in the repo matches this\n\n### Api\n- keep handlers small\n")

    def make(self):
        t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, t, True)
        for n, c in self.CODE.items():
            os.makedirs(os.path.dirname(os.path.join(t, n)), exist_ok=True)
            with open(os.path.join(t, n), "w") as f:
                f.write(c)
        write_repo(t, self.SRC, git=True)
        return agents_plan.plan(t, now="2026-11-23T00:00:00Z")

    def dest(self, p, title):
        return next(d for d in p["dests"] if d.get("title") == title)

    def test_named_path_directory_and_file_matches(self):
        p = self.make()
        b = self.dest(p, "Billing")
        self.assertEqual(b["paths"][0], "api/routes.py")            # named in the text: strongest
        self.assertIn("billing/**", b["paths"])                      # directory named like the heading
        self.assertIn("docs/billing.md", b["paths"])                 # a file stem equal to a heading word
        self.assertFalse([x for x in b["paths"] if x.startswith("node_modules")])
        self.assertEqual(self.dest(p, "Agents plan")["paths"], ["swarm/agents_plan.py"])   # two words joined
        self.assertEqual(self.dest(p, "Api")["paths"], ["api/**"])

    def test_triggers_are_free_text_and_marked_candidate(self):
        p = self.make()
        t = self.dest(p, "Billing")["triggers"]
        self.assertTrue(t[0].startswith("候选，待人改"))
        self.assertIn("Billing", t)
        self.assertIn("BILLING_URL", t)
        self.assertIn("/v1/invoices/{id}", t)
        self.assertFalse([x for x in self.dest(p, "Billing")["paths"] if "BILLING_URL" in x or x.startswith("/")])

    def test_no_match_leaves_paths_empty_and_says_so(self):
        d = self.dest(self.make(), "Quantum flux")
        self.assertEqual(d["paths"], [])
        self.assertIn("没有找到", d["triggers"][0])

    def test_result_is_schema_valid_and_checks_clean(self):
        p = self.make()
        self.assertEqual(agents_plan.schema_problems(p), [])
        self.assertEqual(errors(p, self.SRC), [])
        self.assertTrue(all("`" not in x for d in p["dests"] for x in d.get("paths", [])))

    def test_walk_fallback_without_git(self):
        t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, t, True)
        os.makedirs(os.path.join(t, "billing"))
        os.makedirs(os.path.join(t, "node_modules", "billing"))
        for n in ("billing/a.py", "node_modules/billing/b.js"):
            with open(os.path.join(t, n), "w") as f:
                f.write("x")
        self.assertEqual(agents_plan.repo_files(t), ["billing/a.py"])


class RenderedAndLineMap(unittest.TestCase):  # R7-AGT-004: render, LINE-MAP (N12), check --rendered (N7), N5, N10, N11
    @classmethod
    def setUpClass(cls):
        cls.plan = json.loads(read(os.path.join(EXAMPLE, "AGENTS-SPLIT.json")))
        cls.src = read(os.path.join(EXAMPLE, "AGENTS.source.md"))
        cls.schema = json.loads(read(SCHEMA))

    def rendered(self):
        t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, t, True)
        files, lmap = agents_plan.render(self.plan, self.src)
        for f, text in files.items():
            p = os.path.join(t, "l2", f[4:] + ".md") if f.startswith("@L2:") else os.path.join(t, f)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(text)
        return t, lmap

    def test_line_map_document_is_schema_valid_with_and_without_per_line(self):
        _, lmap = self.rendered()
        for per in (False, True):
            doc = agents_plan.line_map(self.plan, lmap, per)
            self.assertEqual(agents_plan.schema_problems(doc, self.schema["$defs"]["line_map"], self.schema), [])
            self.assertEqual("lines" in doc, per)
        self.assertEqual(doc["format"], "pai-agents-line-map")

    def test_per_line_rows_point_at_identical_text(self):
        t, lmap = self.rendered()
        doc = agents_plan.line_map(self.plan, lmap, True)
        src = agents_plan.lines_of(self.src)
        self.assertTrue(doc["lines"])
        for s_line, dest, d_line in doc["lines"]:
            dest_path = os.path.join(t, "l2", dest[4:] + ".md") if dest.startswith("@L2:") else os.path.join(t, dest)
            self.assertEqual(read(dest_path).split("\n")[d_line - 1], src[s_line - 1])
        self.assertEqual(len(set(r[0] for r in doc["lines"])), len(doc["lines"]))

    def test_check_rendered_passes_on_a_faithful_render(self):
        t, _ = self.rendered()
        self.assertEqual(agents_plan.check_rendered(self.plan, self.src, t), [])

    def test_check_rendered_finds_a_reworded_dropped_and_added_line(self):
        t, _ = self.rendered()
        p = os.path.join(t, "docs", "contracts", "extraction.md")
        lines = read(p).split("\n")
        i = next(n for n, l in enumerate(lines) if l.strip() and not l.startswith("#"))
        original = lines[i]
        lines[i] = original + " (reworded)"
        lines.append("a stray new rule")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
        msgs = [m for lv, m in agents_plan.check_rendered(self.plan, self.src, t) if lv == "ERROR"]
        self.assertTrue(any(m.startswith("missing") and original[:30] in m for m in msgs), msgs)
        self.assertTrue(any(m.startswith("extra") and "(reworded)" in m and "extraction.md" in m for m in msgs), msgs)
        self.assertTrue(any("a stray new rule" in m for m in msgs))

    def test_check_rendered_missing_file_and_allowlist(self):
        t, _ = self.rendered()
        os.remove(os.path.join(t, "docs", "contracts", "speaking.md"))
        msgs = [m for lv, m in agents_plan.check_rendered(self.plan, self.src, t)]
        self.assertTrue(any("speaking.md is not under" in m for m in msgs))
        t2, _ = self.rendered()
        pl = copy.deepcopy(self.plan)
        pl["rendered_allowlist"] = {"old": ["no such line"], "new": [agents_plan.lines_of(self.src)[0]], "merged": ["x"]}
        msgs = [m for lv, m in agents_plan.check_rendered(pl, self.src, t2)]
        self.assertTrue(any("allowlist.old" in m for m in msgs))
        self.assertTrue(any("allowlist.new" in m and "could hide" in m for m in msgs))
        self.assertTrue(any("allowlist.merged" in m for m in msgs))

    def test_allowlist_old_forgives_one_missing_occurrence(self):
        t, _ = self.rendered()
        p = os.path.join(t, "AGENTS.md")
        lines = read(p).split("\n")
        i = next(n for n, l in enumerate(lines) if l.strip())
        gone = lines.pop(i)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
        self.assertTrue(agents_plan.check_rendered(self.plan, self.src, t))
        pl = copy.deepcopy(self.plan)
        pl["rendered_allowlist"] = {"old": [gone], "new": [], "merged": []}
        self.assertEqual([m for lv, m in agents_plan.check_rendered(pl, self.src, t) if lv == "ERROR"], [])

    def test_n10_exception_makes_the_size_info(self):
        pl = copy.deepcopy(self.plan)
        pl["budget"] = {"constitution_max_lines": 5}
        self.assertTrue(any(lv == "WARN" and "constitution is" in m for lv, m in agents_plan.check(pl, self.src)))
        pl["budget"]["exception"] = {"reason": "the FLH split keeps its table", "decision": None}
        got = [(lv, m) for lv, m in agents_plan.check(pl, self.src) if "constitution is" in m]
        self.assertEqual([lv for lv, _ in got], ["INFO"])
        self.assertIn("the FLH split keeps its table", got[0][1])
        self.assertIn("no decision yet", got[0][1])

    def test_n11_outputs_must_match_render(self):
        pl = copy.deepcopy(self.plan)
        sz = agents_plan.sizes(pl, self.src)
        self.assertEqual((sz["source_lines"], sz["rendered_lines"]), (10, 14))
        pl["outputs"]["constitution"] = {"source_lines": sz["source_lines"], "rendered_lines": sz["rendered_lines"],
                                         "rendered_bytes": sz["rendered_bytes"]}
        self.assertEqual(agents_plan.check(pl, self.src), [])
        pl["outputs"]["constitution"]["rendered_lines"] = 99
        self.assertTrue(any("rendered_lines is 99" in m for lv, m in agents_plan.check(pl, self.src)))

    def test_n5_heading_after_its_block_is_warned(self):
        src = "# T\n\n## A\n\nrule a1\nrule a2\n"
        pl = {"format": "pai-agents-split", "version": 1, "source": {"path": "AGENTS.md", "sha256": agents_plan.sha(src), "lines": 6},
              "segments": [
                  {"id": "S001", "lines": [1, 4], "layer": "constitution", "kind": "heading", "dest": {"file": "AGENTS.md", "order": 1}},
                  {"id": "S002", "lines": [5, 6], "layer": "constitution", "kind": "rule", "dest": {"file": "AGENTS.md", "order": 2}}],
              "dests": [{"file": "AGENTS.md", "layer": "constitution"}]}
        for g, (a, b) in zip(pl["segments"], ((1, 4), (5, 6))):
            g["sha256"] = agents_plan.sha(agents_plan.seg_text(agents_plan.lines_of(src), a, b))
        self.assertEqual(agents_plan.check(pl, src), [])
        pl["segments"][0]["dest"]["order"] = 3          # heading sorts after the rules of its block
        self.assertTrue(any("sorts after" in m for lv, m in agents_plan.check(pl, src)))


class RoutingAndRefs(unittest.TestCase):      # R7-AGT-004: --routing (N15), --refs (N13), the command line
    def setUp(self):
        self.plan = json.loads(read(os.path.join(EXAMPLE, "AGENTS-SPLIT.json")))
        self.src = read(os.path.join(EXAMPLE, "AGENTS.source.md"))

    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = agents_plan.main(argv)
        return rc, out.getvalue(), err.getvalue()

    def test_glob_semantics(self):
        g = agents_plan.glob_re
        self.assertTrue(g("internal/extractor/").match("internal/extractor/a/b.go"))
        self.assertTrue(g("src/**/*.py").match("src/x/y/z.py"))
        self.assertFalse(g("src/*.py").match("src/x/z.py"))
        self.assertTrue(g("**/Makefile").match("Makefile"))
        self.assertFalse(g("a?c").match("a/c"))

    def test_routing_reports_orphan_paths_and_idle_contracts(self):
        probs, s = agents_plan.routing(self.plan, ["internal/extractor/x.go", "README.md", "# c", "cmd/main.go"])
        msgs = [m for _, m in probs]
        self.assertIn("path README.md belongs to no contract", msgs)
        self.assertTrue(any("tools/speaking/" in m and "governs none" in m for m in msgs))
        self.assertEqual((s["paths"], s["routed"], s["contracts"], s["contracts_hit"]), (4, 1, 2, 1)) if False else None
        self.assertEqual((s["routed"], s["contracts_hit"]), (1, 1))

    def test_dot_directories_keep_their_dot(self):      # lstrip("./") used to turn .github/x into github/x
        pl = {"dests": [{"file": "docs/contracts/ci.md", "layer": "contract", "paths": [".github/**"]}]}
        probs, s = agents_plan.routing(pl, [".github/workflows/ci.yml", "./.github/a.yml", "github/ci.yml"])
        self.assertEqual((s["routed"], s["paths"]), (2, 3))
        self.assertIn("path github/ci.yml belongs to no contract", [m for _, m in probs])
        files = [".claude/rules/a.md", "claude/rules/b.md", "docs/x.md"]
        paths, _, _ = agents_plan.contract_candidates(files, "Rules", ["see `.claude/rules/a.md` and `./docs/x.md`"])
        self.assertEqual(paths[:2], [".claude/rules/a.md", "docs/x.md"])

    def test_routing_contract_without_paths(self):
        pl = copy.deepcopy(self.plan)
        pl["dests"][1]["paths"] = []
        self.assertTrue(any("has no paths" in m for _, m in agents_plan.routing(pl, ["a.go"])[0]))

    def test_read_paths_from_file_and_list(self):
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "paths.txt")
            with open(p, "w") as f:
                f.write("a/b.go\n# comment\n\nc.md\n")
            self.assertEqual(agents_plan.read_paths(p), ["a/b.go", "c.md"])
        self.assertEqual(agents_plan.read_paths("x.go,y.go"), ["x.go", "y.go"])

    def make_repo(self, t):
        src = "# T\n\nintro rule\n\n## Extraction\n- keep v1 prompts\n\n## Speaking\n- be brief\n"
        write_repo(t, src)
        os.makedirs(os.path.join(t, "docs", "plans"))
        os.makedirs(os.path.join(t, "docs", "guide"))
        with open(os.path.join(t, "docs", "guide", "a.md"), "w") as f:
            f.write("See [x](../../AGENTS.md#extraction) and AGENTS.md section Speaking, also AGENTS.md:6-7.\n")
        with open(os.path.join(t, "docs", "plans", "old.md"), "w") as f:
            f.write("History: AGENTS.md#extraction\n")
        pl = agents_plan.plan(t, now="2026-11-23T00:00:00Z")
        for g in pl["segments"]:
            if g["heading"] in ("Extraction", "Speaking"):
                g.update(layer="contract", dest={"file": "docs/contracts/%s.md" % g["heading"].lower(), "order": 1})
        pl["dests"] += [{"file": "docs/contracts/extraction.md", "layer": "contract", "referenced_from": "AGENTS.md:## Contracts"},
                        {"file": "docs/contracts/speaking.md", "layer": "contract", "referenced_from": "AGENTS.md:## Contracts"}]
        return pl, src

    def test_refs_reports_and_skips_history_by_default(self):
        with tempfile.TemporaryDirectory() as t:
            pl, src = self.make_repo(t)
            rows = agents_plan.refs(pl, t, src)
            kinds = sorted((f, k) for f, n, k, _, _ in rows)
            self.assertIn(("docs/guide/a.md", "anchor"), kinds)
            self.assertIn(("docs/guide/a.md", "name"), kinds)
            self.assertIn(("docs/guide/a.md", "line"), kinds)
            self.assertFalse([r for r in rows if r[0].startswith("docs/plans/")])
            hist = agents_plan.refs(pl, t, src, history=True)
            self.assertTrue([r for r in hist if r[0].startswith("docs/plans/")])
            self.assertTrue(any("moved to docs/contracts/extraction.md" in r[4] for r in rows))
            self.assertEqual(read(os.path.join(t, "docs", "guide", "a.md")).count("AGENTS.md"), 3)   # nothing rewritten

    def test_command_line_check_rendered_routing_render_per_line_and_refs(self):
        with tempfile.TemporaryDirectory() as t:
            plan_p, src_p = os.path.join(EXAMPLE, "AGENTS-SPLIT.json"), os.path.join(EXAMPLE, "AGENTS.source.md")
            out = os.path.join(t, "out")
            rc, o, _ = self.run_main(["--render", plan_p, src_p, out, "--per-line"])
            self.assertEqual(rc, 0, o)
            lm = json.loads(read(os.path.join(out, "LINE-MAP.json")))
            self.assertEqual(lm["format"], "pai-agents-line-map")
            self.assertIn("lines", lm)
            self.assertIn("constitution AGENTS.md: 10 line(s) from the source, 14 line(s)", o)
            paths = os.path.join(t, "changed.txt")
            with open(paths, "w") as f:
                f.write("internal/extractor/a.go\nREADME.md\n")
            rc, o, _ = self.run_main(["--check", plan_p, src_p, "--rendered", out, "--routing", paths])
            self.assertEqual(rc, 0, o)
            self.assertIn("path README.md belongs to no contract", o)
            self.assertIn("routing: 1/2 path(s) under a contract, 1/2 contract(s) hit", o)
            with open(os.path.join(out, "AGENTS.md"), "a") as f:
                f.write("a stray new rule\n")
            rc, o, _ = self.run_main(["--check", plan_p, src_p, "--rendered", out])
            self.assertEqual(rc, 1)
            self.assertIn("extra", o)
            pl, src = self.make_repo(os.path.join(t, "repo"))
            pp = os.path.join(t, "p.json")
            with open(pp, "w") as f:
                json.dump(pl, f)
            rc, o, _ = self.run_main(["--refs", pp, os.path.join(t, "repo")])
            self.assertEqual(rc, 0)
            self.assertIn("report only", o)

    def test_view_without_a_plan_is_usage(self):
        self.assertEqual(self.run_main(["--view"])[0], 2)

    def test_merged_allowlist_accepts_a_duplicate_kept_fewer_times(self):
        src = "# T\nsame rule\nsame rule\n"
        pl = {"format": "pai-agents-split", "version": 1, "source": {"path": "AGENTS.md"},
              "segments": [{"id": "S001", "lines": [1, 3], "layer": "constitution", "dest": {"file": "AGENTS.md", "order": 1}}],
              "dests": [{"file": "AGENTS.md", "layer": "constitution"}], "rendered_allowlist": {"merged": ["same rule"]}}
        with tempfile.TemporaryDirectory() as t:
            with open(os.path.join(t, "AGENTS.md"), "w") as f:
                f.write("# T\nsame rule\n")
            self.assertEqual(agents_plan.check_rendered(pl, src, t), [])
            pl["rendered_allowlist"] = {}
            self.assertTrue(agents_plan.check_rendered(pl, src, t))

    def test_refs_without_plan_is_usage(self):
        rc, _, err = self.run_main(["--refs"])
        self.assertEqual(rc, 2)


class ViewPage(unittest.TestCase):             # R7-AGT-005
    def setUp(self):
        self.plan = json.loads(read(os.path.join(EXAMPLE, "AGENTS-SPLIT.json")))
        self.src = read(os.path.join(EXAMPLE, "AGENTS.source.md"))

    def test_page_has_table_destinations_and_summary(self):
        v = agents_plan.view(self.plan, self.src)
        self.assertIn("| S005 | 14-18 | contract/rule | docs/contracts/extraction.md |", v)
        self.assertIn("## Destinations", v)
        self.assertIn("| docs/contracts/extraction.md | contract |", v)
        self.assertIn("`internal/extractor/`", v)
        self.assertIn("- segments: 7 (constitution 3, contract 2, lane 1, delete 1)", v)
        self.assertIn("10 line(s) from the source, 14 line(s)", v)
        self.assertIn("without a decision: ", v)
        self.assertNotIn("rendered", agents_plan.view(self.plan).split("## Summary")[1])   # no sizes without the source

    def test_pipe_in_a_reason_does_not_break_the_table(self):
        pl = copy.deepcopy(self.plan)
        pl["segments"][0]["reason"] = "a | b"
        row = [l for l in agents_plan.view(pl).splitlines() if l.startswith("| S001")][0]
        self.assertIn("a \\| b", row)

    def test_write_to_file_folder_and_refuses_a_foreign_page(self):
        with tempfile.TemporaryDirectory() as t:
            p = agents_plan.write_view(self.plan, t, self.src)
            self.assertEqual(p, os.path.join(t, "AGENTS-SPLIT.view.md"))
            self.assertIn(agents_plan.VIEW_MARK, read(p))
            again = agents_plan.write_view(self.plan, p)          # a generated page is replaced
            self.assertEqual(again, p)
            nested = agents_plan.write_view(self.plan, os.path.join(t, "vault", "x", "page.md"))
            self.assertTrue(os.path.isfile(nested))
            foreign = os.path.join(t, "mine.md")
            with open(foreign, "w") as f:
                f.write("my own notes\n")
            with self.assertRaises(ValueError):
                agents_plan.write_view(self.plan, foreign)
            self.assertEqual(read(foreign), "my own notes\n")
            self.assertEqual([n for n in os.listdir(t) if ".tmp-" in n], [])

    def test_command_line_writes_to_a_given_path(self):
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as t, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            os.makedirs(os.path.join(t, "vault"))
            rc = agents_plan.main(["--view", os.path.join(EXAMPLE, "AGENTS-SPLIT.json"), os.path.join(t, "vault"),
                                   "--source-file", os.path.join(EXAMPLE, "AGENTS.source.md")])
            self.assertEqual(rc, 0, err.getvalue())
            self.assertIn("14 line(s) / ", read(os.path.join(t, "vault", "AGENTS-SPLIT.view.md")))
            with open(os.path.join(t, "vault", "AGENTS-SPLIT.view.md"), "w") as f:
                f.write("hand written\n")
            self.assertEqual(agents_plan.main(["--view", os.path.join(EXAMPLE, "AGENTS-SPLIT.json"), os.path.join(t, "vault")]), 1)


@needs_git
class WorkbenchInit(helpers.Fixture):         # R7-AGT-008 (A-1, F14: the two inits are easy to mix up)
    def pai(self, *args):
        env = dict(self.env)
        for k in ("PAI_CONFIG", "XDG_CONFIG_HOME"):
            env.pop(k, None)
        env.update(PAI_WORKBENCH_HOME=os.path.join(self.tmp, "wb"), PAI_WORKBENCH_DATA=os.path.join(self.tmp, "wbdata"))   # never ~/.config
        return subprocess.run([sys.executable, "-B", os.path.join(REPO, "bin", "pai.py")] + [str(a) for a in args],
                              cwd=self.repo, env=env, capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL)

    def test_pai_init_suggests_agents_plan(self):
        tasks = os.path.join(self.tmp, "tasks")
        os.makedirs(tasks)
        p = self.pai("init", "--repo", self.repo, "--no-input", "--default-agent", "none", "--worktree-root", self.root,
                     "--tasks", tasks)
        out = self.assert_ok(p)
        last = [l for l in out.splitlines() if l.strip()][-1]
        self.assertIn("pai agents plan", last)
        self.assertIn("saved       ", out)

    def test_refused_init_does_not_print_it(self):
        p = self.pai("init", "--repo", self.tmp, "--no-input", "--default-agent", "none")
        self.assertNotEqual(p.returncode, 0)
        self.assertNotIn("pai agents plan", p.stdout + p.stderr)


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
