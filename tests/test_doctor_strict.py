"""`pai doctor` checks every configuration field (A3, R7-INIT-008): a wrong field in any of the three files is a
PROBLEM with its file, line and fix, and doctor exits 1; the three files must agree (F21). Temporary folders only."""
import contextlib
import io
import os
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pai import cli, doctor, initcfg  # noqa: E402

PAI_VARS = ("PAI_HOME", "PAI_CONFIG", "PAI_ROUND_CONFIG", "PAI_ROUND_HOME", "PAI_WORKBENCH_HOME", "XDG_CONFIG_HOME",
            "XDG_DATA_HOME")


class StrictDoctor(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.t = os.path.realpath(self._t.name)
        self.home = os.path.join(self.t, "pai-home")
        self.repo = os.path.join(self.t, "repo")
        self.vault = os.path.join(self.t, "vault")
        os.makedirs(self.repo)
        os.makedirs(os.path.join(self.vault, "Agent Inbox"))
        env = {k: v for k, v in os.environ.items() if k not in PAI_VARS}
        env.update(PAI_HOME=self.home, HOME=self.t)
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        cwd = os.getcwd()
        os.chdir(self.t)
        self.addCleanup(os.chdir, cwd)
        self.paths = initcfg.paths("practice", self.repo)
        initcfg.core_project(self.paths["core"], "practice", self.repo, self.vault,
                             header=initcfg.core_header(self.paths), write=True)
        initcfg.round_project(self.paths["round"], "practice", vault=self.vault, search=self.t, base_branch="main",
                              trusted_root=self.paths["trusted_root"], work_root=self.paths["work_root"],
                              origin_url="/abs/practice.git", core_config=self.paths["core"], write=True)
        os.makedirs(os.path.dirname(self.paths["workbench"]))
        Path(self.paths["workbench"]).write_text('[project]\nname = "practice"\nrepo = %s\n' % initcfg._q(self.repo))  # TOML-quoted: backslashes on Windows

    def doctor(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.main(["doctor", *args])
        return code, out.getvalue()

    def edit(self, path, old, new):
        text = Path(path).read_text()
        self.assertIn(old, text)
        Path(path).write_text(text.replace(old, new, 1))

    def test_good_configuration(self):
        code, out = self.doctor("practice")
        self.assertEqual(code, 0, out)
        self.assertIn("ok       round configuration", out)
        self.assertIn("ok       workbench project file(s) practice", out)

    def test_wrong_core_field_stops_with_its_line(self):
        self.edit(self.paths["core"], "budget_chars = 24000", "budget_chars = 24000\nbudget_char = 1")
        code, out = self.doctor("practice")
        self.assertEqual(code, 1)
        line = next(l for l in out.splitlines() if "budget_char:" in l)
        self.assertRegex(line, r"^PROBLEM  .*config\.toml line \d+: projects\.practice\.budget_char: unknown field "
                               r"\(did you mean budget_chars\?\)$")
        self.assertIn("→ remove it or correct its name", out)
        self.assertNotIn("roots valid", out)  # a configuration with a wrong field is not used further

    def test_wrong_round_field(self):
        self.edit(self.paths["round"], 'base_branch = "main"', 'base_branch = "main"\nbase_brnch = "x"')
        code, out = self.doctor("practice")
        self.assertEqual(code, 1)
        self.assertIn("project.practice.base_brnch: unknown field (did you mean base_branch?)", out)

    def test_round_run_add_round_docs(self):  # a12 F2: off unless round.toml says so
        with open(self.paths["round"], "a", encoding="utf-8") as f:
            f.write("\n[run]\nadd_round_docs = true\n")
        code, out = self.doctor("practice")
        self.assertEqual(code, 0, out)
        self.edit(self.paths["round"], "\nadd_round_docs = true", '\nadd_round_docs = "yes"')
        code, out = self.doctor("practice")
        self.assertEqual(code, 1)
        self.assertIn("run.add_round_docs", out)

    def test_wrong_workbench_field(self):
        Path(self.paths["workbench"]).write_text('[project]\nname = "practice"\n[run]\nworkerz = 2\n')
        code, out = self.doctor("practice")
        self.assertEqual(code, 1)
        self.assertIn("practice.toml line 4: run.workerz: unknown setting", out)

    def test_files_must_agree(self):
        other = os.path.join(self.t, "other-vault")
        os.makedirs(os.path.join(other, "Agent Inbox"))
        self.edit(self.paths["round"], 'vault = %s' % initcfg._q(self.vault), 'vault = %s' % initcfg._q(other))
        Path(self.paths["workbench"]).write_text('[project]\nname = "practice"\nrepo = %s\n' % initcfg._q(self.t))
        code, out = self.doctor("practice")
        self.assertEqual(code, 1)
        self.assertIn("round.toml vault %s is not the core configuration's vault" % other, out)
        self.assertIn("the workbench project's repo %s is not the core configuration's repo" % self.t, out)

    def test_missing_round_file_is_information(self):
        os.remove(self.paths["round"])
        code, out = self.doctor("practice")
        self.assertEqual(code, 0, out)
        self.assertIn("info     no round configuration", out)

    def test_round_without_origin_is_a_warning(self):
        self.edit(self.paths["round"], 'origin_url = "/abs/practice.git"\n', "")
        code, out = self.doctor("practice")
        self.assertEqual(code, 0, out)
        self.assertIn("WARNING  ", out)
        self.assertIn("neither github nor origin_url", out)

    def test_rows_for_the_workbench_doctor(self):
        rows = doctor.config_rows()
        self.assertEqual([(r["tool"], r["state"]) for r in rows], [("config core", "ok"), ("config round", "ok")])
        self.edit(self.paths["round"], 'base_branch = "main"', 'base_branch = "a..b"')
        row = doctor.config_rows()[1]
        self.assertEqual(row["state"], "missing")
        self.assertIn("must be a branch name", row["detail"])
        self.assertIn("base_branch", row["detail"])
        self.assertEqual((row["need"], row["fix"]), ("essential", "nano " + shlex.quote(self.paths["round"])))

    def test_fix_command_is_one_shell_word_when_the_path_has_a_space(self):
        """P29B-002: the `fix` line is meant to be copied into a shell."""
        import shlex
        folder = os.path.join(self.t, "my config")
        os.makedirs(folder)
        spaced = os.path.join(folder, "round.toml")
        text = Path(self.paths["round"]).read_text().replace('base_branch = "main"', 'base_branch = "a..b"')
        Path(spaced).write_text(text)
        with mock.patch.object(doctor.config, "round_config_path", lambda cwd=None: (spaced, "test")):
            row = doctor.config_rows()[1]
        self.assertEqual(row["state"], "missing")
        self.assertEqual(shlex.split(row["fix"]), ["nano", spaced])


if __name__ == "__main__":
    unittest.main()
