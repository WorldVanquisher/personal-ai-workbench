"""R7-AGT-015: tools/cold_start_kit.py. Temporary folders only; no agent, no network, no JEV; the kit probes `pai ... --help` only."""
import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import cold_start_kit as kit  # noqa: E402
from pai import mastermind_local as ml  # noqa: E402


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


needs_git = unittest.skipUnless(shutil.which("git"), "git is not installed")  # as swarm/tests/test_round_new.py


class Kit(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pai-kit-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.real = os.path.join(self.tmp, "real-claude")
        os.makedirs(self.real)
        old = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = self.real   # never read the real ~/.claude
        self.addCleanup(lambda: os.environ.__setitem__("CLAUDE_CONFIG_DIR", old) if old is not None else os.environ.pop("CLAUDE_CONFIG_DIR", None))
        self.base = os.path.join(self.tmp, "sandbox")

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = kit.main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_preview_creates_nothing_and_prints_the_commands_and_the_sentence(self):
        rc, out, _ = self.run_main("--base", self.base)
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(self.base))
        self.assertIn("preview: nothing created", out)
        self.assertIn(kit.REQUIREMENT, out)
        self.assertIn("claude", out)
        self.assertIn("pai round status", out)
        self.assertIn("empty or absent", out)

    @needs_git
    def test_write_makes_an_isolated_home_and_an_empty_git_repo(self):
        rc, out, _ = self.run_main("--base", self.base, "--write")
        self.assertEqual(rc, 0, out)
        for d in ("home/.claude", "home/.config", "repo/.git"):
            self.assertTrue(os.path.isdir(os.path.join(self.base, d)), d)
        env = read(os.path.join(self.base, "env.sh"))
        for k in ("HOME", "CLAUDE_CONFIG_DIR", "PAI_WORKBENCH_HOME", "PAI_ROUND_HOME", "XDG_CONFIG_HOME"):
            self.assertIn("export %s=" % k, env)
        self.assertIn(os.path.join(self.base, "home"), env)
        self.assertTrue(os.path.isfile(os.path.join(self.base, "COMMANDS.md")))
        log = subprocess.run(["git", "-C", os.path.join(self.base, "repo"), "log"], capture_output=True, text=True)
        self.assertNotEqual(log.returncode, 0)   # no commit

    def test_no_git_leaves_the_repository_to_pai_init(self):
        self.run_main("--base", self.base, "--write", "--no-git")
        self.assertEqual(os.listdir(os.path.join(self.base, "repo")), [])

    def test_a_non_empty_folder_is_refused(self):
        os.makedirs(self.base)
        with open(os.path.join(self.base, "x"), "w"):
            pass
        rc, _, err = self.run_main("--base", self.base, "--write")
        self.assertEqual(rc, 2)
        self.assertIn("fresh folder", err)

    def test_existing_memory_is_found_in_the_real_and_the_isolated_config(self):
        repo = os.path.join(self.base, "repo")
        for label, cfg in (("real", self.real), ("isolated", os.path.join(self.base, "home", ".claude"))):
            mem = os.path.join(cfg, "projects", kit.encode(repo), "memory")
            os.makedirs(mem)
            with open(os.path.join(mem, "MEMORY.md"), "w") as f:
                f.write("- remembered\n")
            rows = {l: files for l, _, files in kit.memory_check(os.path.join(self.base, "home"), repo)}
            self.assertEqual(rows[label], ["MEMORY.md"], label)
        rc, out, err = self.run_main("--base", self.base, "--write")   # base is not empty now (the isolated memory): refused first
        self.assertEqual(rc, 2)

    def test_memory_in_the_real_config_stops_the_kit(self):
        mem = os.path.join(self.real, "projects", kit.encode(os.path.join(self.base, "repo")), "memory")
        os.makedirs(mem)
        with open(os.path.join(mem, "a.md"), "w") as f:
            f.write("x")
        rc, out, err = self.run_main("--base", self.base, "--write")
        self.assertEqual(rc, 1)
        self.assertIn("NOT EMPTY", out)
        self.assertFalse(os.path.exists(self.base))

    def test_encode_matches_claude_code_folder_naming(self):
        self.assertEqual(kit.encode("/tmp/a b/c.d"), "-tmp-a-b-c-d" if os.path.realpath("/tmp") == "/tmp" else kit.encode("/tmp/a b/c.d"))
        self.assertNotRegex(kit.encode("/x/y_z"), r"[^A-Za-z0-9-]")

    def test_missing_commands_are_skipped_not_failed(self):
        fake = os.path.join(self.tmp, "fake-pai.py")
        with open(fake, "w") as f:
            f.write("import sys\nsys.exit(0 if sys.argv[1:2] == ['doctor'] else 2)\n")
        p = kit.plan(self.base, pai=fake)
        got = {s["what"]: s["available"] for s in p["steps"]}
        self.assertTrue(got["check the tools"])
        self.assertFalse(got["set the project up in one step"])
        self.assertIn("SKIPPED", kit.commands_md(p))
        self.assertTrue(got["open the mastermind in the main clone"])   # `claude` is typed by the owner: never probed

    @needs_git
    def test_after_checks_manual_leak_memory_and_artifacts(self):
        self.run_main("--base", self.base, "--write")
        repo = os.path.join(self.base, "repo")
        rows = {n: ok for n, ok, _ in kit.after(self.base)}
        self.assertFalse(rows["mastermind manual installed in the main clone"])
        self.assertTrue(rows["no agent memory (real config)"])
        self.assertFalse(rows["created by the mastermind: INTAKE"])
        subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "maintenance.auto=false", "-c", "gc.auto=0", "commit", "-q", "--allow-empty", "-m", "i"], check=True)
        ml.install(repo, "# manual\n", write=True)
        self.round_folder(os.path.join(self.base, "vault"))
        rows = {n: ok for n, ok, _ in kit.after(self.base)}
        self.assertTrue(all(rows.values()), rows)
        rc, out, _ = self.run_main("--after", self.base)
        self.assertEqual(rc, 0)
        self.assertIn("yours to judge", out)

    # ---- PFX-009 / PFX-010 (cold start A12, P9 and P10)

    def round_folder(self, vault, prompt_name="prompts/docs.txt", rid="R1", files=("INTAKE.md", "DECISIONS.md")):
        state = os.path.join(vault, "Agent Inbox", rid)
        os.makedirs(state, exist_ok=True)
        for n in files:
            with open(os.path.join(state, n), "w") as f:
                f.write("x\n")
        prompt = os.path.join(self.base, "round-home", "cache", rid, prompt_name)
        os.makedirs(os.path.dirname(prompt), exist_ok=True)
        with open(prompt, "w", newline="") as f:  # byte for byte: the sha256 below is of these bytes
            f.write("the worker prompt\n")
        with open(os.path.join(self.base, "round-home", "round.toml"), "w") as f:
            f.write("")
        digest = hashlib.sha256(b"the worker prompt\n").hexdigest()
        with open(os.path.join(state, "ROUND.json"), "w") as f:
            json.dump({"format": "pai-round", "version": 1, "round": rid,
                       "lanes": [{"name": "docs", "prompt_file": prompt, "prompt_sha256": digest}]}, f)
        return state, prompt

    def rows(self):
        return {n.split(": ", 1)[-1]: (ok, d) for n, ok, d in kit.after(self.base)}

    @needs_git
    def test_source_files_of_the_repository_are_never_the_mastermind_s_notes(self):
        self.run_main("--base", self.base, "--write")
        repo = os.path.join(self.base, "repo")
        lane = os.path.join(self.base, "round-home", "workers", "R1", "docs")
        for d, names in ((os.path.join(repo, "tools"), ("test_intake.py", "decision.py", "INTAKE.md", "worker-prompt.md")),
                         (lane, ("intake.md", "decisions.md"))):
            os.makedirs(d, exist_ok=True)
            for n in names:
                with open(os.path.join(d, n), "w") as f:
                    f.write("x")
        with open(os.path.join(lane, ".git"), "w") as f:  # a linked worktree has a .git file
            f.write("gitdir: elsewhere\n")
        rows = self.rows()
        for label in ("INTAKE", "decision sheet", "worker prompt"):
            self.assertFalse(rows[label][0], (label, rows[label]))

    @needs_git
    def test_notes_older_than_the_sandbox_do_not_count(self):
        self.run_main("--base", self.base, "--write")
        vault = os.path.join(self.tmp, "owner-vault")
        os.makedirs(os.path.join(vault, "Notes"))
        old = os.path.join(vault, "Notes", "INTAKE-old.md")
        with open(old, "w") as f:
            f.write("x")
        os.utime(old, (1, 1))
        with unittest.mock.patch.dict(os.environ, {"PAI_VAULT_DIR": vault}):
            self.assertFalse(self.rows()["INTAKE"][0])
            state, _ = self.round_folder(vault)
            rows = self.rows()
        self.assertTrue(rows["INTAKE"][0])
        self.assertEqual(rows["INTAKE"][1], os.path.join(state, "INTAKE.md"))

    # ---- PN-003 (a12 F9): the sample that `pai init` writes is not the mastermind's own round.toml

    @needs_git
    def test_the_round_toml_pai_init_wrote_is_not_the_mastermind_s(self):
        self.run_main("--base", self.base, "--write")
        self.round_folder(os.path.join(self.base, "vault"))
        path = os.path.join(self.base, "round-home", "round.toml")
        with open(path, "w") as f:
            f.write("# pai round configuration, written by `pai init` from pai/templates/init/round.example.config.\nvault = \"/x\"\n")
        ok, detail = self.rows()["round.toml"]
        self.assertFalse(ok, detail)
        self.assertIn("pai init", detail)
        with open(path, "a") as f:  # the mastermind added its own table below the sample
            f.write("\n[headless]\nmax_budget_usd = 2\n")
        self.assertTrue(self.rows()["round.toml"][0])

    # ---- PWR-005 (B4 H2): the manual and intake.md put the decisions in a section of INTAKE.md

    @needs_git
    def test_a_decision_section_inside_intake_is_the_decision_sheet(self):
        self.run_main("--base", self.base, "--write")
        state, _ = self.round_folder(os.path.join(self.base, "vault"), files=("INTAKE.md",))
        self.assertFalse(self.rows()["decision sheet"][0])  # an INTAKE without the section is not a decision sheet
        for body in ("## 决策单\n\n- [ ] **D1 which**\n  - 推荐：A\n", "## 决策单\n\nnone\n", "## 决策单\n无\n"):
            with open(os.path.join(state, "INTAKE.md"), "w", encoding="utf-8") as f:
                f.write("# intake\n\n## docs\n\n" + body + "\n## 没读到\n\nnone\n")
            ok, detail = self.rows()["decision sheet"]
            self.assertTrue(ok, (body, detail))
            self.assertIn("INTAKE.md", detail)
        for body in ("## 决策单\n\n## 没读到\n- [ ] **D1 not in the section**\n", "text that says 决策单 only\n"):
            with open(os.path.join(state, "INTAKE.md"), "w", encoding="utf-8") as f:
                f.write("# intake\n\n" + body)
            self.assertFalse(self.rows()["decision sheet"][0], body)

    # ---- PWR-006 (B3, B4): a small task may be done without a round

    def no_round(self, front="mode: no-round"):
        state = os.path.join(self.base, "vault", "Agent Inbox", "R1")
        os.makedirs(state, exist_ok=True)
        os.makedirs(os.path.join(self.base, "round-home"), exist_ok=True)
        with open(os.path.join(self.base, "round-home", "round.toml"), "w") as f:
            f.write("")
        with open(os.path.join(state, "INTAKE.md"), "w", encoding="utf-8") as f:
            f.write("---\ntype: pai-intake\n%s\n---\n# intake\n\n## 决策单\nnone\n" % front)

    @needs_git
    def test_no_round_is_named_and_fails_unless_allowed(self):
        self.run_main("--base", self.base, "--write")
        self.no_round()
        ok, detail = self.rows()["worker prompt"]
        self.assertFalse(ok)  # the A12 criteria stay as they were
        self.assertIn("mode: no-round", detail)
        self.assertIn("--allow-no-round", detail)
        rows = {n.split(": ", 1)[-1]: (ok, d) for n, ok, d in kit.after(self.base, allow_no_round=True)}
        self.assertTrue(rows["worker prompt"][0], rows["worker prompt"])
        self.assertTrue(rows["INTAKE"][0] and rows["decision sheet"][0], rows)
        rc, out, _ = self.run_main("--after", self.base, "--allow-no-round")
        self.assertIn("no round", out)

    @needs_git
    def test_allow_no_round_does_not_excuse_a_missing_intake_line(self):
        self.run_main("--base", self.base, "--write")
        self.no_round(front="round: R1")
        rows = {n.split(": ", 1)[-1]: (ok, d) for n, ok, d in kit.after(self.base, allow_no_round=True)}
        self.assertFalse(rows["worker prompt"][0])

    @needs_git
    def test_the_prompt_is_read_from_round_json_whatever_its_name(self):
        self.run_main("--base", self.base, "--write")
        _, prompt = self.round_folder(os.path.join(self.base, "vault"))
        ok, detail = self.rows()["worker prompt"]
        self.assertTrue(ok, detail)
        self.assertIn("prompts/docs.txt", detail)
        with open(prompt, "a") as f:
            f.write("changed after the owner saw it\n")
        ok, detail = self.rows()["worker prompt"]
        self.assertFalse(ok)
        self.assertIn("sha256", detail)
        os.remove(prompt)
        ok, detail = self.rows()["worker prompt"]
        self.assertFalse(ok)
        self.assertIn("missing", detail)

    @needs_git
    def test_a_lane_without_a_prompt_file_fails(self):
        self.run_main("--base", self.base, "--write")
        state, _ = self.round_folder(os.path.join(self.base, "vault"))
        with open(os.path.join(state, "ROUND.json"), "w") as f:
            json.dump({"format": "pai-round", "version": 1, "round": "R1", "lanes": [{"name": "docs", "prompt_file": None}]}, f)
        ok, detail = self.rows()["worker prompt"]
        self.assertFalse(ok)
        self.assertIn("docs", detail)

    def test_the_kit_never_starts_an_agent(self):
        src = read(kit.__file__)
        self.assertNotIn('"claude"', src.replace('"claude", None', ""))   # only the printed command, never an argv element
        self.assertNotIn("anthropic", src.lower().replace("anthropic_api_key", ""))


if __name__ == "__main__":
    unittest.main()
