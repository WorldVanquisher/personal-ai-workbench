"""R7-AGT-015: tools/cold_start_kit.py. Temporary folders only; no agent, no network, no JEV; the kit probes `pai ... --help` only."""
import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import cold_start_kit as kit  # noqa: E402
from pai import mastermind_local as ml  # noqa: E402


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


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

    def test_after_checks_manual_leak_memory_and_artifacts(self):
        self.run_main("--base", self.base, "--write")
        repo = os.path.join(self.base, "repo")
        rows = {n: ok for n, ok, _ in kit.after(self.base)}
        self.assertFalse(rows["mastermind manual installed in the main clone"])
        self.assertTrue(rows["no agent memory (real config)"])
        self.assertFalse(rows["created by the mastermind: INTAKE"])
        subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty", "-m", "i"], check=True)
        ml.install(repo, "# manual\n", write=True)
        os.makedirs(os.path.join(self.base, "vault"))
        for n in ("INTAKE-todo.md", "decision-1.md", "round.toml", "worker-prompt.md"):
            with open(os.path.join(self.base, "vault", n), "w"):
                pass
        rows = {n: ok for n, ok, _ in kit.after(self.base)}
        self.assertTrue(all(rows.values()), rows)
        rc, out, _ = self.run_main("--after", self.base)
        self.assertEqual(rc, 0)
        self.assertIn("yours to judge", out)

    def test_the_kit_never_starts_an_agent(self):
        src = read(kit.__file__)
        self.assertNotIn('"claude"', src.replace('"claude", None', ""))   # only the printed command, never an argv element
        self.assertNotIn("anthropic", src.lower().replace("anthropic_api_key", ""))


if __name__ == "__main__":
    unittest.main()
