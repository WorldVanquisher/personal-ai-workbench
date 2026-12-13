"""The one-step `pai init` (docs/INIT.md, R7-20261123 INIT lane).

Block A: the templates in pai/templates/init/ (R7-INIT-002), the strict configuration checks
(R7-INIT-003) and the write preview (R7-INIT-004). Temporary folders only; git runs only inside
temporary repositories, with a test identity under example.invalid."""
import argparse
import contextlib
import fnmatch
import io
import os
import shutil
import stat
import types
import re
import shlex
import subprocess
import sys
import tempfile
import json
import tomllib
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import build_bundle  # noqa: E402
from pai import config, initcfg  # noqa: E402


@contextlib.contextmanager
def manual_module(fake):
    """Stand in for the agents lane's pai.mastermind_local (None: this pai has none). `from pai import mastermind_local`
    reads the package attribute before sys.modules, so once any earlier test imported the real module, patching
    sys.modules alone is not enough: the attribute is replaced too, and put back afterwards."""
    import pai
    missing = object()
    old = pai.__dict__.pop("mastermind_local", missing)
    if fake is not None:
        pai.mastermind_local = fake
    try:
        with mock.patch.dict(sys.modules, {"pai.mastermind_local": fake}):
            yield
    finally:
        pai.__dict__.pop("mastermind_local", None)
        if old is not missing:
            pai.mastermind_local = old

GIT_ENV = {"GIT_AUTHOR_NAME": "PAI Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
           "GIT_COMMITTER_NAME": "PAI Test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "maintenance.auto",
           "GIT_CONFIG_VALUE_0": "false", "GIT_CONFIG_KEY_1": "gc.auto", "GIT_CONFIG_VALUE_1": "0"}
MACHINE = re.compile(r"/srv/|/mnt/|/media/|/opt/|/var/|/tmp/|worldvanquisher|example\.invalid")


def sample_values(repo="/abs/repo", vault="/abs/vault", home="/abs/home"):
    """Values pai init would fill in, with neutral absolute paths."""
    return {
        "PROJECT": "practice", "REPO": repo, "VAULT": vault, "PAI_HOME": home,
        "CORE_CONFIG": home + "/config.toml", "ROUND_CONFIG": home + "/round.toml",
        "WORKBENCH_PROJECT": home + "/workbench/projects/practice.toml", "JEV_WHERE": "none",
        "SEARCH": os.path.dirname(repo), "GITHUB": None, "ORIGIN_URL": home + "/remotes/practice.git",
        "BASE_BRANCH": "main", "TRUSTED_ROOT": home + "/workers/{round}",
        "WORK_ROOT": home + "/cache/{project}-{round}", "TEST_COMMAND": "`make test`",
        "MEMORY": "PAI/memory", "INBOX": "Agent Inbox",
    }


def git(cwd, *args):
    env = dict(os.environ, **GIT_ENV)
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True)


needs_git = unittest.skipUnless(shutil.which("git"), "git is not installed")  # as swarm/tests/test_round_new.py
# an absolute path in a fixture: "/abs/x" is not absolute on Windows, where it needs a drive (config.is_absolute)
ABS = "C:/abs" if os.name == "nt" else "/abs"


class Templates(unittest.TestCase):
    """R7-INIT-002: the files pai init writes are generated from these, never from code strings."""

    def test_every_template_is_known_and_present(self):
        on_disk = set(os.listdir(initcfg.TEMPLATE_DIR))
        self.assertEqual(on_disk, set(initcfg.TEMPLATES))
        for name in initcfg.TEMPLATES:
            self.assertTrue(initcfg.template(name).endswith("\n"), name)

    def test_toml_templates_parse_raw_and_rendered(self):
        for name, (_, toml) in initcfg.TEMPLATES.items():
            if not toml:
                continue
            with self.subTest(name=name):
                tomllib.loads(initcfg.template(name))  # placeholders sit inside strings only
                text = initcfg.render_template(initcfg.template(name), sample_values(), toml=True)
                self.assertNotIn("{{", text)
                tomllib.loads(text)

    def test_rendered_core_config_is_a_valid_project(self):
        with tempfile.TemporaryDirectory() as t:
            repo, vault, home = (os.path.join(t, d) for d in ("repo", "vault", "home"))
            os.makedirs(repo)
            os.makedirs(os.path.join(vault, "Agent Inbox"))
            text = initcfg.render_template(initcfg.template("example.config"), sample_values(repo, vault, home), toml=True)
            data = tomllib.loads(text)
            self.assertEqual(list(data["projects"]), ["practice"])
            project = config.from_dict("practice", data["projects"]["practice"])
            self.assertEqual(project.memory_rel, "PAI/memory")  # F23: pai writes below PAI/ only
            self.assertEqual(data["pai"]["round_config"], home + "/round.toml")
            self.assertEqual(data["secrets"], {"jev": "none"})

    def test_rendered_round_toml_has_explicit_paths_and_origin(self):
        values = sample_values()
        data = tomllib.loads(initcfg.render_template(initcfg.template("round.example.config"), values, toml=True))
        p = data["project"]["practice"]
        self.assertEqual(p["origin_url"], values["ORIGIN_URL"])  # F4: exact URL for a non-GitHub origin
        self.assertNotIn("github", p)  # its line is commented out, not left empty
        self.assertEqual(p["trusted_root"], "/abs/home/workers/{round}")  # F13: explicit, in the home
        self.assertEqual(p["work_root"], "/abs/home/cache/{project}-{round}")
        self.assertEqual(data["pai"]["core_config"], "/abs/home/config.toml")  # F21: they know each other
        values.update(GITHUB="owner/practice", ORIGIN_URL=None)
        p = tomllib.loads(initcfg.render_template(initcfg.template("round.example.config"), values, toml=True))["project"]["practice"]
        self.assertEqual((p.get("github"), p.get("origin_url")), ("owner/practice", None))

    def test_no_machine_paths(self):
        for name in initcfg.TEMPLATES:
            text = initcfg.template(name)
            with self.subTest(name=name):
                self.assertIsNone(build_bundle.DEV_PATH.search(text))
                self.assertIsNone(MACHINE.search(text))
                for value in re.findall(r'"([^"]*)"', text):  # every quoted value is a placeholder or relative
                    self.assertFalse(value.startswith(("/", "~", "\\")) or re.match(r"[A-Za-z]:\\", value), value)

    def test_env_example_has_template_values_only(self):
        lines = [l for l in initcfg.template("env.example").splitlines() if l.strip() and not l.startswith("#")]
        self.assertTrue(lines)
        for line in lines:
            self.assertRegex(line, r"^[A-Z][A-Z0-9_]*=$")

    @needs_git
    def test_gitignore_fragment_ignores_env_but_not_the_example(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(git(t, "init", "-q").returncode, 0)
            Path(t, ".gitignore").write_text(initcfg.template("gitignore.template"), encoding="utf-8")
            for name, ignored in ((".env", True), (".env.local", True), (".env.example", False), ("README.md", False)):
                with self.subTest(name=name):
                    self.assertEqual(git(t, "check-ignore", "-q", name).returncode == 0, ignored)

    def test_claude_md_imports_agents_md(self):
        self.assertEqual(initcfg.template("CLAUDE.md.template"), "@AGENTS.md\n")

    def test_agents_md_is_a_short_skeleton(self):
        text = initcfg.template("AGENTS.md.template")
        self.assertLessEqual(len(text.splitlines()), 60)
        self.assertEqual(set(initcfg.PLACEHOLDER.findall(text)), {"PROJECT", "TEST_COMMAND"})
        self.assertIn("proposals/AGENTS-", text)  # L3: agents propose, never edit L0

    def test_names_ship_and_are_not_read_as_instructions(self):
        allow = set(build_bundle.read_allowlist(str(ROOT)))
        for name in initcfg.TEMPLATES:
            rel = "pai/templates/init/" + name
            with self.subTest(name=name):
                self.assertIn(rel, allow)
                self.assertFalse(any(fnmatch.fnmatchcase(name.casefold(), p.casefold()) for p in build_bundle.FORBIDDEN))
                # a file named AGENTS.md, CLAUDE.md or .gitignore here would act on this repository itself
                self.assertNotIn(name, ("AGENTS.md", "CLAUDE.md", ".gitignore", ".env.example"))

    def test_render_rules(self):
        self.assertEqual(initcfg.render_template('a = "{{X}}"', {"X": 'q"\\'}, toml=True), 'a = "q\\"\\\\"')
        self.assertEqual(tomllib.loads(initcfg.render_template('a = "{{X}}"', {"X": 'q"\\'}, toml=True))["a"], 'q"\\')
        self.assertEqual(initcfg.render_template('a = "{{X}}"\nb = 1', {"X": None}, toml=True), '# a = ""\nb = 1')
        with self.assertRaisesRegex(config.ConfigError, "without a value: Y"):
            initcfg.render_template("{{Y}}", {})



GOOD_CORE = """[pai]
format = "pai-config/1"

[secrets]
jev = "none"

[projects.practice]
repo = "/abs/repo"
vault = "/abs/vault"
memory = "PAI/memory"
inbox = "Agent Inbox"
budget_chars = 24000
""".replace("/abs", ABS)
GOOD_ROUND = """vault = "~/vault"
search = ["~/code"]

[project.practice]
origin_url = "/abs/home/remotes/practice.git"
base_branch = "main"
trusted_root = "~/code/practice-workers/{round}"

[routing]
default_model = "sonnet"
default_effort = "medium"

[routing.lanes.docs]
model = "haiku"
effort = "low"

[routing.kinds]
feature = { model = "sonnet", effort = "medium" }

[budget]
jev_usd_per_mtok = 0.042
"""


def one(problems):
    """The single error of a check, as (line, field, message)."""
    errors = [p for p in problems if p.level == "error"]
    assert len(errors) == 1, [str(p) for p in problems]
    return errors[0].line, errors[0].field, errors[0].message


class PrepareRefusal(unittest.TestCase):
    def test_a_control_character_in_a_path_is_refused_not_a_traceback(self):
        """P29B-005: TOML cannot hold a raw DEL (U+007F); `pai init KEY --repo ...` used to end in a TOMLDecodeError traceback."""
        a = dict(name="", repo=ABS + "/r", instructions=[], repo_docs=[], instruction_always=[], vault=ABS + "/v\x7fx",
                 memory="m", inbox="i", markdown_roots=[], project_notes=[], proposal_files=[], budget=24000)
        with self.assertRaises(config.ConfigError) as cm:
            initcfg.prepare("t", a)
        self.assertIn("control character", str(cm.exception))


class StrictConfig(unittest.TestCase):
    """R7-INIT-003 (A3): every kind of mistake is named with its line, field and a fix."""

    def core(self, text):
        return one(config.check_core(text, "config.toml"))

    def round_(self, text):
        return one(config.check_round(text, "round.toml"))

    def test_good_files_have_no_problem(self):
        self.assertEqual(config.check_core(GOOD_CORE), [])
        self.assertEqual(config.check_round(GOOD_ROUND), [])
        self.assertEqual(config.check_round(GOOD_ROUND + "\n[headless]\nmax_budget_usd = 3\n"), [])  # PFX-011
        self.assertTrue(config.check_round(GOOD_ROUND + "\n[headless]\nmax_budget_usd = 0\n"))

    def test_df1_drill_files_pass(self):
        """The hand-written files of the DF1-20261123 drill (_fixtures/df1/run/), machine paths replaced."""
        core = ('[projects.practice]\nname = "practice"\nrepo = "/abs/home/pai-dogfood/practice"\n'
                'instructions = ["README.md"]\nrepo_docs = []\ninstruction_always = []\n'
                'vault = "/abs/vault/PAI-dogfood"\nmemory = "Agent Inbox/DF1-20261123"\ninbox = "Agent Inbox"\n'
                'markdown_roots = []\nproject_notes = []\nproposal_files = ["knowledge-proposals.md"]\nexclude = []\n'
                'budget_chars = 24000\nmax_section_chars = 2500\nrequired_section_chars = 1500\n').replace("/abs", ABS)
        self.assertEqual(config.check_core(core), [])
        rnd = ('vault = "/abs/vault/PAI-dogfood"\nsearch = ["/abs/home/pai-dogfood"]\nsearch_depth = 2\n\n'
               '[project.practice]\ngithub = "dogfood/practice"\nbase_branch = "main"\n'
               'trusted_root = "/abs/home/pai-dogfood/workers/{round}"\n'
               'work_root = "/abs/home/pai-dogfood/cache/{project}-{round}"\ntmux_session = "practice-DF1"\n').replace("/abs", ABS)
        self.assertEqual(config.check_round(rnd), [])

    def test_syntax_error_names_its_line(self):
        line, field, msg = self.core(GOOD_CORE + "[projects.x\n")
        self.assertEqual((line, field), (13, "(file)"))
        self.assertIn("not valid TOML", msg)

    def test_unknown_field_suggests_the_right_one(self):
        self.assertEqual(self.round_(GOOD_ROUND.replace("origin_url =", "orign_url =")),
                         (5, "project.practice.orign_url", "unknown field (did you mean origin_url?)"))
        self.assertEqual(self.core(GOOD_CORE + "budgt_chars = 3\n"),
                         (13, "projects.practice.budgt_chars", "unknown field (did you mean budget_chars?)"))

    def test_unknown_table_and_top_level_field(self):
        self.assertEqual(self.core(GOOD_CORE.replace("[secrets]", "[secret]")),
                         (4, "secret", "unknown table (did you mean secrets?)"))
        self.assertEqual(self.round_("serch = []\n" + GOOD_ROUND), (1, "serch", "unknown field (did you mean search?)"))

    def test_missing_required_field(self):
        line, field, msg = self.core(GOOD_CORE.replace('repo = "%s/repo"\n' % ABS, ""))
        self.assertEqual((line, field, msg), (7, "projects.practice", "repo is missing; it is required"))

    def test_wrong_types(self):
        cases = [
            (GOOD_CORE.replace('"%s/vault"' % ABS, "3"), "projects.practice.vault", "must be a string (got an integer)"),
            (GOOD_CORE.replace("24000", '"24000"'), "projects.practice.budget_chars", "must be a whole number (got a string)"),
            (GOOD_CORE.replace("24000", "true"), "projects.practice.budget_chars", "must be a whole number (got true/false)"),
            (GOOD_CORE + 'instructions = "AGENTS.md"\n', "projects.practice.instructions", "must be a list (got a string)"),
        ]
        for text, field, msg in cases:
            with self.subTest(field=field, msg=msg):
                self.assertEqual(self.core(text)[1:], (field, msg))

    def test_paths(self):
        self.assertEqual(self.core(GOOD_CORE.replace('"%s/repo"' % ABS, '"repo"'))[1:],
                         ("projects.practice.repo", "must be an absolute path (got 'repo')"))
        self.assertEqual(self.core(GOOD_CORE.replace('"PAI/memory"', '"../memory"'))[1:],
                         ("projects.practice.memory", "must be a path relative to its root, without '..' (got '../memory')"))
        self.assertEqual(self.core(GOOD_CORE.replace('"Agent Inbox"', '"%s/inbox"' % ABS))[2],
                         "must be a path relative to its root, without '..' (got '%s/inbox')" % ABS)
        self.assertEqual(self.round_(GOOD_ROUND.replace('"~/vault"', '"vault"'))[1:],
                         ("vault", "must be an absolute path or start with ~/ (got 'vault')"))
        self.assertEqual(self.round_(GOOD_ROUND.replace('["~/code"]', '["~/code", "code"]'))[2],
                         "entry 2: must be an absolute path or start with ~/ (got 'code')")

    def test_ranges_and_choices(self):
        self.assertEqual(self.core(GOOD_CORE.replace("24000", "100"))[2], "must be between 2000 and 200000 (got 100)")
        self.assertEqual(self.core(GOOD_CORE.replace('jev = "none"', 'jev = "keyring"'))[1:],
                         ("secrets.jev", "must be one of store, file, env, none (got 'keyring')"))
        self.assertEqual(self.core(GOOD_CORE.replace("pai-config/1", "pai-config/2"))[2],
                         "must be \"pai-config/1\" (got 'pai-config/2')")
        self.assertEqual(self.round_(GOOD_ROUND.replace('effort = "low"', 'effort = "huge"'))[1:],
                         ("routing.lanes.docs.effort", "must be one of low, medium, high, xhigh, max (got 'huge')"))
        self.assertEqual(self.round_(GOOD_ROUND.replace("0.042", '"0.042"'))[2], "must be a number (got a string)")
        self.assertEqual(self.round_(GOOD_ROUND.replace('search = ["~/code"]', 'search = ["~/code"]\nsearch_depth = 11'))[2],
                         "must be between 1 and 10 (got 11)")

    def test_round_values(self):
        cases = [
            ('origin_url = "/abs/home/remotes/practice.git"', 'github = "practice"', "must be \"OWNER/NAME\" (got 'practice')"),
            ('base_branch = "main"', 'base_branch = "a..b"', "must be a branch name such as main (got 'a..b')"),
            ('origin_url = "/abs/home/remotes/practice.git"', 'origin_url = "https://me:pw@git.example.invalid/x.git"',
             "contains a password: give the URL without it (Git's credential helper keeps it)"),
            ('default_model = "sonnet"', 'default_model = "son net"',
             "must be a model name such as sonnet or claude-sonnet-5-5 (got 'son net')"),
        ]
        for old, new, msg in cases:
            with self.subTest(new=new):
                self.assertEqual(self.round_(GOOD_ROUND.replace(old, new))[2], msg)

    def test_secrets_never_in_a_file(self):
        for text, field in ((GOOD_CORE + 'api_key = "sk-SECRET"\n', "projects.practice.api_key"),
                            ('token = "sk-SECRET"\n' + GOOD_CORE, "token")):
            with self.subTest(field=field):
                self.assertEqual(self.core(text)[1:], (field, "looks like a key or password: keys never belong in a "
                                                              "configuration file"))
                self.assertNotIn("SECRET", "\n".join(str(p) for p in config.check_core(text)))  # never echoed

    def test_project_names_and_missing_projects(self):
        self.assertEqual(self.core("[pai]\n")[1:], ("projects", "no [projects.NAME] table"))
        self.assertEqual(self.core(GOOD_CORE.replace("projects.practice", "projects.Practice"))[2],
                         "project name must be 1-32 characters of a-z, 0-9, _ and -, starting with a letter or digit")
        warn = [p for p in config.check_round(GOOD_ROUND.replace('origin_url = "/abs/home/remotes/practice.git"\n', ""))]
        self.assertEqual([(p.level, p.field) for p in warn], [("warning", "project.practice")])

    def test_problem_text_has_file_line_field_and_fix(self):
        p = [x for x in config.check_round(GOOD_ROUND.replace("origin_url =", "orign_url ="), "/x/round.toml")
             if x.level == "error"][0]
        self.assertEqual(str(p).splitlines()[0], "/x/round.toml line 5: project.practice.orign_url: unknown field "
                                                 "(did you mean origin_url?)")
        self.assertTrue(str(p).splitlines()[1].startswith("  fix: "))

    def test_workbench_file_gets_line_numbers(self):
        text = '[project]\nname = "practice"\n[run]\nworkerz = 2\n[agents.claude]\neffort = "huge"\n'
        got = [(p.line, p.field) for p in config.check_workbench(text)]
        self.assertEqual(got, [(4, "run.workerz"), (6, "agents.claude.effort")])

    def test_check_file_reports_a_missing_file(self):
        with tempfile.TemporaryDirectory() as t:
            p = config.check_file("round", os.path.join(t, "round.toml"))
        self.assertEqual([(x.field, x.message) for x in p], [("(file)", "does not exist")])

    def test_config_md_lists_every_field(self):
        for name in ("CONFIG.md", "CONFIG.zh-CN.md"):  # the Chinese twin lists the same fields
            with self.subTest(doc=name):
                self._lists_every_field((ROOT / "docs" / name).read_text(encoding="utf-8"))

    def _lists_every_field(self, doc):
        for fields in (config.CORE_FIELDS, config.ROUND_FIELDS):
            for table, spec in fields.items():
                for key in spec:
                    short = key if table in ("", "pai", "secrets", "projects.*", "project.*") else \
                        table.replace(".*", ".KIND" if "kinds" in table else ".LANE") + "." + key
                    with self.subTest(table=table, key=key):
                        self.assertIn("`%s`" % short, doc)
        sys.path.insert(0, str(ROOT / "swarm"))
        import wbconfig
        for table, key, *_ in wbconfig.SCHEMA:
            self.assertIn("`%s.%s`" % (table, key), doc)



def snapshot(root):
    """Every path below root with its size and mtime: proof that nothing was written."""
    out = {}
    for d, dirs, files in os.walk(root):
        for n in dirs + files:
            st = os.lstat(os.path.join(d, n))
            out[os.path.relpath(os.path.join(d, n), root)] = (st.st_size, st.st_mtime_ns)
    return out


class Preview(unittest.TestCase):
    """R7-INIT-004 (F23): what init would write, in three groups, computed without writing."""

    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        t = self._t.name
        self.repo, self.home, self.vault = (os.path.join(t, d) for d in ("repo", "home", "vault"))
        for d in (self.repo, self.home, self.vault):
            os.makedirs(d)
        self.configs = {"core": os.path.join(self.home, "config.toml"), "round": os.path.join(self.home, "round.toml"),
                        "workbench": os.path.join(self.home, "workbench", "projects", "practice.toml")}

    def plan(self, managed=True, files=("Agent Inbox/", "PAI/memory/"), **kw):
        return initcfg.plan_files("practice", self.repo, self.configs, self.vault, managed, files, **kw)

    def states(self, items, group):
        return {i.rel: i.state for i in items if i.group == group}

    def test_empty_folders_everything_new_and_nothing_written(self):
        before = snapshot(self._t.name)
        items = self.plan(git_pointers={"pai.config": self.configs["core"]})
        self.assertEqual(snapshot(self._t.name), before)
        self.assertEqual([i.group for i in items], ["repository"] * 6 + ["configuration"] * 3 + ["vault"] * 2)
        self.assertEqual(set(i.state for i in items if i.rel != os.path.join(".git", "config")), {"new"})
        self.assertEqual(self.states(items, "configuration"),
                         {"config.toml": "new", "round.toml": "new", os.path.join("workbench", "projects", "practice.toml"): "new"})
        text = initcfg.format_plan(items)
        self.assertEqual([l.split()[0] for l in text.splitlines() if not l.startswith(" ")],
                         ["repository", "configuration", "vault"])

    def test_existing_repository_files_are_left_alone(self):
        Path(self.repo, "AGENTS.md").write_text("# mine\n", encoding="utf-8")
        Path(self.repo, "CLAUDE.md").write_text("# no import here\n", encoding="utf-8")
        Path(self.repo, ".gitignore").write_text("node_modules/\n.env\n", encoding="utf-8")
        items = {i.rel: i for i in self.plan()}
        self.assertEqual(items["AGENTS.md"].state, "exists")
        self.assertEqual(items["CLAUDE.md"].state, "exists")
        self.assertIn("no @AGENTS.md line", items["CLAUDE.md"].note)
        self.assertEqual((items[".gitignore"].state, items[".gitignore"].note), ("update", "+ .env.*, !.env.example"))
        Path(self.repo, ".gitignore").write_text(initcfg.template("gitignore.template"), encoding="utf-8")
        Path(self.repo, "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
        items = {i.rel: i for i in self.plan()}
        self.assertEqual((items[".gitignore"].state, items["CLAUDE.md"].state), ("exists", "exists"))

    def test_manual_states(self):
        self.assertEqual({i.rel: i.state for i in self.plan()}["CLAUDE.local.md"], "new")
        self.assertEqual({i.rel: i.state for i in self.plan(manual_action="unchanged")}["CLAUDE.local.md"], "exists")
        self.assertNotIn("CLAUDE.local.md", {i.rel for i in self.plan(manual=False)})

    def test_existing_configuration_gets_a_table_appended_or_is_left_alone(self):
        Path(self.configs["core"]).write_text('[projects.other]\nrepo = "/x"\n', encoding="utf-8")
        Path(self.configs["round"]).write_text('[project.practice]\ngithub = "o/p"\n', encoding="utf-8")
        items = {i.rel: i for i in self.plan()}
        self.assertEqual((items["config.toml"].state, items["config.toml"].note), ("update", "+ core: [projects.practice]"))
        self.assertEqual(items["round.toml"].state, "exists")
        Path(self.configs["core"]).write_text("[projects.other\n", encoding="utf-8")
        item = {i.rel: i for i in self.plan()}["config.toml"]
        self.assertEqual(item.state, "exists")
        self.assertIn("not valid TOML", item.note)

    def test_owner_vault_only_below_pai(self):
        ok = self.plan(managed=False, files=("Agent Inbox/", "PAI/memory/", "PAI/prompts/COORDINATOR.md"))
        self.assertEqual(self.states(ok, "vault"),
                         {"Agent Inbox/": "new", "PAI/memory/": "new", "PAI/prompts/COORDINATOR.md": "new"})  # PFX-014
        for bad in ("Agent Inbox/x.md", "Agent Inbox2/", "99 Templates/PAI/x.md", "PAI/../x.md", "/abs/PAI/x.md", "PAIX/y.md"):
            with self.subTest(bad=bad), self.assertRaises(config.ConfigError):
                self.plan(managed=False, files=(bad,))
        with self.assertRaises(config.ConfigError):
            self.plan(managed=True, files=("../outside/",))

    def test_vault_confirmation(self):
        self.assertTrue(initcfg.needs_vault_confirmation(self.plan(managed=False, files=("PAI/memory/",)), False))
        self.assertFalse(initcfg.needs_vault_confirmation(self.plan(), True))
        os.makedirs(os.path.join(self.vault, "PAI", "memory"))
        self.assertFalse(initcfg.needs_vault_confirmation(self.plan(managed=False, files=("PAI/memory/",)), False))



# ================================================================ Block B: the one-step flow (R7-INIT-006..014)

PAI_VARS = ("PAI_HOME", "PAI_CONFIG", "PAI_ROUND_CONFIG", "PAI_ROUND_HOME", "PAI_WORKBENCH_HOME", "PAI_WORKBENCH_DATA",
            "PAI_SWARM_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "VAULT", "PAI_ROUND")


def init_args(**kw):
    base = dict(yes=True, repo=None, name="", new=False, clone=None, remote_url=None, base=None, default_agent=None,
                model=None, effort=None, check=None, vault=None, jev=None, no_manual=False, config=None)
    base.update(kw)
    return argparse.Namespace(**base)


class Sandbox(unittest.TestCase):
    """A fresh HOME (and PAI_HOME unless told otherwise) for each test; nothing outside the temporary folder."""
    use_home = True

    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.t = os.path.realpath(self._t.name)
        self.home = os.path.join(self.t, "home")
        self.pai_home = os.path.join(self.t, "pai-home")
        self.work = os.path.join(self.t, "work")
        for d in (self.home, self.work):
            os.makedirs(d)
        env = {k: v for k, v in os.environ.items() if k not in PAI_VARS}
        env.update(GIT_ENV, HOME=self.home, USERPROFILE=self.home)  # Windows' expanduser reads USERPROFILE, not HOME
        # `pai init` makes its own bare practice remote and pushes into it, and a local push runs receive-pack there without
        # GIT_ENV's variables (a local transport does not pass them on), so each push would start a detached
        # `git maintenance run --auto`. receive-pack does read the global configuration: GIT_CONFIG_GLOBAL names a file with
        # the same settings, in the test's own folder. (swarm/tests/test_git_isolation.py counts the maintenance of a push.)
        settings = {"maintenance.auto": "false", "gc.auto": "0", "receive.autogc": "false"}
        gitconfig = os.path.join(self.t, "gitconfig")
        with open(gitconfig, "w") as f:
            f.write("".join("[%s]\n\t%s = %s\n" % (k.split(".")[0], k.split(".")[1], v) for k, v in settings.items()))
        env["GIT_CONFIG_GLOBAL"] = gitconfig
        if self.use_home:
            env["PAI_HOME"] = self.pai_home
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)

    def folder(self, name="practice"):
        d = os.path.join(self.work, name)
        os.makedirs(d, exist_ok=True)
        return d

    def init(self, folder, **kw):
        out = io.StringIO()
        os.chdir(folder)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = initcfg.run(init_args(**kw), out=lambda s="", end="\n": out.write(s + end))
        return code, out.getvalue()


class RepoStep(Sandbox):
    """R7-INIT-006 (A1, A13): new repository, clone, the main clone of an existing one, a linked worktree refused."""

    @needs_git
    def test_states(self):
        d = self.folder()
        self.assertEqual(initcfg.repo_state(d), ("none", d))
        initcfg.create_repo(d)
        sub = os.path.join(d, "sub")
        os.makedirs(sub)
        self.assertEqual(initcfg.repo_state(sub), ("main", d))
        Path(d, "f").write_text("x\n")
        git(d, "add", "f")
        git(d, "commit", "-qm", "x")
        lane = os.path.join(self.work, "lane")
        self.assertEqual(git(d, "worktree", "add", "-q", lane).returncode, 0)
        self.assertEqual(initcfg.repo_state(lane), ("linked", d))

    def test_clone_dest(self):
        empty = self.folder("empty")
        self.assertEqual(initcfg.clone_dest("https://example.invalid/o/proj.git", empty), empty)
        Path(empty, "x").write_text("x")
        self.assertEqual(initcfg.clone_dest("git@example.invalid:o/proj.git", empty), os.path.join(empty, "proj"))

    @needs_git
    def test_local_remote_and_first_commit(self):
        d = initcfg.create_repo(self.folder())
        bare = os.path.join(self.t, "remotes", "practice.git")
        initcfg.make_local_remote(d, bare, "main")
        self.assertEqual(initcfg.remote_url(d), bare)
        Path(d, "README.md").write_text("# p\n")
        self.assertIsNone(initcfg.first_commit(d, ["README.md"], "main", push=True))
        self.assertTrue(git(bare, "rev-parse", "--verify", "refs/heads/main").stdout.strip())
        with self.assertRaises(initcfg.InitStop):
            initcfg.make_local_remote(d, bare, "main")  # never over an existing folder

    @needs_git
    def test_the_first_push_into_the_practice_remote_starts_no_git_maintenance(self):
        """The practice remote is made by pai init itself, so no test helper can write into it: what keeps a push into it
        quiet is the isolation of the sandbox (the global git configuration file it names, which a local push's receive-pack
        does read)."""
        trace = os.path.join(self.t, "trace2")
        os.makedirs(trace)
        d = initcfg.create_repo(self.folder())
        bare = os.path.join(self.t, "remotes", "practice.git")
        initcfg.make_local_remote(d, bare, "main")
        Path(d, "README.md").write_text("# p\n")
        with mock.patch.dict(os.environ, {"GIT_TRACE2_EVENT": trace}):
            self.assertIsNone(initcfg.first_commit(d, ["README.md"], "main", push=True))
        started = []
        for n in os.listdir(trace):
            with open(os.path.join(trace, n)) as f:
                started += [e for e in map(json.loads, f) if e.get("event") == "child_start" and "maintenance" in e.get("argv", [])]
        self.assertEqual(started, [])
        self.assertTrue(git(bare, "rev-parse", "--verify", "refs/heads/main").stdout.strip())
        self.assertTrue(os.listdir(trace), "the trace saw the push at all")

    @needs_git
    def test_no_identity_no_commit(self):
        d = initcfg.create_repo(self.folder())
        Path(d, "README.md").write_text("# p\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["GIT_CONFIG_GLOBAL"] = os.path.join(self.t, "empty-gitconfig")
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        with mock.patch.dict(os.environ, env, clear=True):
            why = initcfg.first_commit(d, ["README.md"], "main", push=False)
        self.assertIn("git config --global user.name", why)
        self.assertFalse(initcfg.has_commit(d))

    def test_github_slug(self):
        self.assertEqual(initcfg.github_slug("git@github.com:Owner/Repo.git"), "Owner/Repo")
        self.assertEqual(initcfg.github_slug("https://github.com/o/r"), "o/r")
        self.assertIsNone(initcfg.github_slug("/srv/git/r.git"))


class Flow(Sandbox):
    """R7-INIT-007, 009, 010: one run writes the repository files, the three configurations and the vault."""

    @needs_git
    def test_undo_commands_quote_paths_with_spaces(self):
        """P29B-001: the `undo: rm -rf ...` lines are meant to be copied into a shell, so a folder with a space in its
        name must come out as one word (unquoted, `rm -rf /a/My Folder/.git` removes /a/My and ./Folder/.git)."""
        import shlex
        d = self.folder("my practice")
        code, out = self.init(d)
        self.assertEqual(code, 0, out)
        undo = [l.split("undo: ", 1)[1].rstrip(")") for l in out.splitlines() if l.startswith("created ") and "(undo: " in l and "rm -rf" in l]
        self.assertEqual(len(undo), 2, out)
        self.assertEqual(shlex.split(undo[0]), ["rm", "-rf", os.path.join(d, ".git")])
        remote = os.path.join(self.pai_home, "remotes", "my-practice.git")
        self.assertEqual([shlex.split(c) for c in undo[1].split("; ")],
                         [["git", "remote", "remove", "origin"], ["rm", "-rf", remote]])

    @needs_git
    def test_a_home_with_a_space_still_gives_a_valid_round_toml(self):
        """P29B-004: the practice remote lives under PAI_HOME. With a space in that path the origin_url that init wrote
        was refused by its own validation ("must not contain spaces"), and editing it by hand could not help."""
        os.environ["PAI_HOME"] = os.path.join(self.t, "Jo Smith", "pai")  # restored by the sandbox's patch
        d = self.folder()
        code, out = self.init(d)
        self.assertEqual(code, 0, out)
        self.assertNotIn("PROBLEM", out)
        bare = os.path.join(os.environ["PAI_HOME"], "remotes", "practice.git")
        self.assertTrue(os.path.isdir(bare))
        undo = next(l for l in out.splitlines() if l.startswith("created ") and "local remote" in l).split("undo: ", 1)[1]
        self.assertEqual([shlex.split(c) for c in undo.rstrip(")").split("; ")],  # the path, not its file:// form, is removed
                         [["git", "remote", "remove", "origin"], ["rm", "-rf", bare]])
        origin = initcfg._git_out(d, "remote", "get-url", "origin")
        self.assertTrue(origin.startswith("file:///") and "Jo%20Smith" in origin, origin)
        self.assertEqual(initcfg._git_out(d, "ls-remote", "origin", "refs/heads/main").split()[1], "refs/heads/main")
        round_toml = initcfg.paths("practice", d, os.environ)["round"]
        with open(round_toml, encoding="utf-8") as f:
            self.assertIn('origin_url = "%s"' % origin, f.read())
        self.assertEqual(config.check_file("round", round_toml), [])

    @needs_git
    def test_empty_folder_yes(self):
        d = self.folder()
        code, out = self.init(d)
        self.assertEqual(code, 0, out)
        for f in ("AGENTS.md", "CLAUDE.md", ".env.example", ".gitignore"):
            self.assertTrue(os.path.isfile(os.path.join(d, f)), f)
        self.assertEqual(Path(d, "CLAUDE.md").read_text(), "@AGENTS.md\n")
        self.assertIn("# practice: rules", Path(d, "AGENTS.md").read_text())
        self.assertEqual(git(d, "log", "--format=%s").stdout.strip(), "Start the repository (pai init)")
        self.assertEqual(git(d, "status", "--porcelain").stdout, "")
        core, rnd = os.path.join(self.pai_home, "config.toml"), os.path.join(self.pai_home, "round.toml")
        wbp = os.path.join(self.pai_home, "workbench", "projects", "practice.toml")
        self.assertEqual(config.check_file("core", core), [])
        self.assertEqual(config.check_file("round", rnd), [])
        self.assertEqual(config.check_file("workbench", wbp), [])
        if os.name != "nt":  # no 0o600 on Windows
            self.assertEqual(stat.S_IMODE(os.stat(core).st_mode), 0o600)
        r = tomllib.loads(Path(rnd).read_text())["project"]["practice"]
        self.assertEqual(r["origin_url"], os.path.join(self.pai_home, "remotes", "practice.git"))  # F4
        self.assertEqual(r["trusted_root"], os.path.join(self.pai_home, "workers", "{round}"))  # F13
        self.assertEqual(r["work_root"], os.path.join(self.pai_home, "cache", "{project}-{round}"))
        data = tomllib.loads(Path(core).read_text())
        self.assertEqual(data["pai"]["round_config"], rnd)  # F21: they name each other
        self.assertEqual(tomllib.loads(Path(rnd).read_text())["pai"]["core_config"], core)
        vault = data["projects"]["practice"]["vault"]
        for sub in ("Agent Inbox", "PAI/memory", "PAI/prompts", "PAI/templates"):
            self.assertTrue(os.path.isdir(os.path.join(vault, sub)), sub)
        self.assertEqual(config.git_pointers(d)["pai.config"], core)
        rec = json.loads(Path(self.pai_home, "init", "practice.json").read_text())
        self.assertIn(core, [e["path"] for e in rec["entries"]])
        self.assertIn("Next: pai doctor practice", out)

    @needs_git
    def test_second_run_changes_nothing(self):
        d = self.folder()
        self.assertEqual(self.init(d)[0], 0)
        before = snapshot(self.t)
        code, out = self.init(d)
        self.assertEqual(code, 0, out)
        after = snapshot(self.t)
        changed = sorted(k for k in after if before.get(k) != after[k] and os.path.isfile(os.path.join(self.t, k))
                         and not k.endswith(os.path.join("init", "practice.json")))  # the record lists each run
        self.assertEqual(changed, [])
        self.assertIn("exists", out)

    @needs_git
    def test_existing_repository_is_filled_not_overwritten(self):
        d = initcfg.create_repo(self.folder())
        Path(d, "AGENTS.md").write_text("# mine\n")
        Path(d, "CLAUDE.md").write_text("# mine too\n")
        Path(d, ".gitignore").write_text("build/\n")
        git(d, "add", ".")
        git(d, "commit", "-qm", "mine")
        code, out = self.init(d)
        self.assertEqual(code, 0, out)
        self.assertEqual(Path(d, "AGENTS.md").read_text(), "# mine\n")
        self.assertEqual(Path(d, "CLAUDE.md").read_text(), "# mine too\n")
        self.assertIn("no @AGENTS.md line", out)
        self.assertEqual(Path(d, ".gitignore").read_text().splitlines()[-3:], [".env", ".env.*", "!.env.example"])
        self.assertEqual(git(d, "rev-list", "--count", "HEAD").stdout.strip(), "1")  # never commits here
        self.assertIn("git add .env.example .gitignore", out)

    @needs_git
    def test_linked_worktree_refused(self):
        d = initcfg.create_repo(self.folder())
        Path(d, "f").write_text("x")
        git(d, "add", "f")
        git(d, "commit", "-qm", "x")
        lane = os.path.join(self.work, "lane")
        git(d, "worktree", "add", "-q", lane)
        with self.assertRaises(initcfg.InitStop) as cm:
            self.init(lane)
        self.assertIn("main clone (%s)" % d, str(cm.exception))

    @needs_git
    def test_clone(self):
        src = initcfg.create_repo(self.folder("src"))
        Path(src, "README.md").write_text("# src\n")
        git(src, "add", "README.md")
        git(src, "commit", "-qm", "src")
        bare = os.path.join(self.t, "origin.git")
        git(self.t, "clone", "-q", "--bare", src, bare)
        git(bare, "config", "receive.autogc", "false")  # a local push does not pass GIT_CONFIG_COUNT on to receive-pack
        d = self.folder("dest")
        code, out = self.init(d, clone=bare)
        self.assertEqual(code, 0, out)
        self.assertEqual(initcfg.remote_url(d), bare)
        r = tomllib.loads(Path(self.pai_home, "round.toml").read_text())["project"]["dest"]
        self.assertEqual((r["origin_url"], r["base_branch"]), (bare, "main"))
        self.assertEqual(git(d, "rev-list", "--count", "HEAD").stdout.strip(), "1")  # a clone is not a new repo

    @needs_git
    def test_github_origin_writes_github_not_origin_url(self):
        d = initcfg.create_repo(self.folder())
        code, out = self.init(d, remote_url="git@github.com:Owner/practice.git")
        r = tomllib.loads(Path(self.pai_home, "round.toml").read_text())["project"]["practice"]
        self.assertEqual((r.get("github"), r.get("origin_url")), ("Owner/practice", None))
        self.assertIn("git push -u origin main", out)  # init never pushes to a real remote

    @needs_git
    def test_owner_vault_only_below_pai(self):
        vault = os.path.join(self.t, "Vault")
        os.makedirs(os.path.join(vault, "99 Templates"))
        d = self.folder()
        before = set(snapshot(vault))
        code, out = self.init(d, vault=vault)
        self.assertEqual(code, 0, out)
        new = set(snapshot(vault)) - before
        self.assertTrue(new)
        self.assertTrue(all(p.split(os.sep)[0] == "PAI" or p.rstrip(os.sep) == "Agent Inbox" for p in new),
                        sorted(new))  # F23; PFX-014: plus the empty Agent Inbox/

    @needs_git
    def test_manual_is_installed_through_the_agents_installer(self):
        calls = []
        made = []
        real_text = initcfg.coordinator_text

        def text_spy(*a, **k):
            made.append(real_text(*a, **k))
            return made[-1]

        class MastermindError(Exception):
            pass

        def install(repo, text, write=False):
            calls.append((repo, write, text in made))  # the text init made for this project (F12)
            if write:
                Path(repo, "CLAUDE.local.md").write_text("<!-- pai-mastermind/1 begin -->\n")
            return {"ok": True, "action": "create", "path": os.path.join(repo, "CLAUDE.local.md")}
        fake = types.SimpleNamespace(install=install, MastermindError=MastermindError)
        d = self.folder()
        with manual_module(fake), mock.patch.object(initcfg, "coordinator_text", text_spy):
            code, out = self.init(d)
        self.assertEqual(code, 0, out)
        self.assertTrue(made and all(made), "init made the manual text")
        self.assertEqual([c[1] for c in calls], [True])  # a new repository: nothing to preview, one install after "yes"
        self.assertTrue(all(c[0] == d and c[2] for c in calls))
        self.assertIn("CLAUDE.local.md", out)
        calls.clear()
        existing = initcfg.create_repo(self.folder("existing"))
        with manual_module(fake):
            code, out = self.init(existing)
        self.assertEqual([c[1] for c in calls], [False, True])  # an existing repository: preview, then install

        def refuse(repo, text, write=False):
            raise MastermindError("CLAUDE.local.md is tracked by git: untrack it")
        fake.install = refuse
        d2 = self.folder("other")
        with manual_module(fake):
            code, out = self.init(d2)
        self.assertEqual(code, 1, out)  # a PROBLEM line, and the rest of init still ran
        self.assertIn("PROBLEM     mastermind manual: CLAUDE.local.md is tracked by git: untrack it", out)
        self.assertTrue(os.path.isfile(os.path.join(d2, "AGENTS.md")))
        initcfg.create_repo(d3 := self.folder("third"))
        with manual_module(fake):
            code, out = self.init(d3)
        self.assertIn("skipped  CLAUDE.local.md", out)  # an existing repository: the preview already says why

    @needs_git
    def test_no_manual_without_the_installer(self):
        d = self.folder()
        with manual_module(None):
            code, out = self.init(d)
        self.assertEqual(code, 0)
        self.assertIn("no pai/mastermind_local.py", out)

    def test_not_a_terminal_without_yes(self):
        with mock.patch.object(sys.stdin, "isatty", return_value=False), self.assertRaises(initcfg.InitStop) as cm:
            initcfg.run(init_args(yes=False))
        self.assertEqual(cm.exception.code, 2)

    @needs_git
    def test_questions_take_answers(self):
        d = self.folder()
        answers = iter(["", "demo", "", "", "", "test=true", "", "none", "y"])
        os.chdir(d)
        out = io.StringIO()
        with contextlib.redirect_stderr(io.StringIO()):
            code = initcfg.run(init_args(yes=False), out=lambda s="", end="\n": out.write(s + end),
                               inp=lambda: next(answers, "y"))
        self.assertEqual(code, 0, out.getvalue())
        wb = tomllib.loads(Path(self.pai_home, "workbench", "projects", "demo.toml").read_text())
        self.assertEqual(wb["review"]["checks"]["test"], ["true"])
        self.assertIn("`true`", Path(d, "AGENTS.md").read_text())


class FlowEdges(Sandbox):
    """Self-review (R7-INIT-017): what init does before "Write these?", the key, the places it refuses."""

    def answer(self, folder, answers, **kw):
        os.chdir(folder)
        out = io.StringIO()
        it = iter(answers)
        with contextlib.redirect_stderr(io.StringIO()):
            code = initcfg.run(init_args(yes=False, **kw), out=lambda s="", end="\n": out.write(s + end),
                               inp=lambda: next(it, ""))
        return code, out.getvalue()

    @needs_git
    def test_no_to_the_preview_leaves_nothing(self):
        d = self.folder()
        before = snapshot(self.t)
        code, out = self.answer(d, ["", "", "", "", "", "", "", "", "n"])
        self.assertEqual(code, 1, out)
        self.assertIn("Nothing was written.", out)
        self.assertIn(".git/", out)  # the new repository is in the preview ...
        self.assertEqual(snapshot(self.t), before)  # ... and was not made: no .git, no remote, no file

    @needs_git
    def test_key_place_file_asks_for_the_key(self):
        d = self.folder()
        os.chdir(d)
        out = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()):
            code = initcfg.run(init_args(jev="file"), out=lambda s="", end="\n": out.write(s + end),
                               getkey=lambda: "sk-FAKE-INIT")
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("TYPESAFE_API_KEY=sk-FAKE-INIT", Path(self.pai_home, "jev.env").read_text())
        self.assertNotIn("sk-FAKE", out.getvalue())
        self.assertEqual(tomllib.loads(Path(self.pai_home, "config.toml").read_text())["secrets"]["jev"], "file")
        code, text = self.init(self.folder("other"), jev="store")
        self.assertIn("JEV key: store; no key entered yet: run `pai init --api`", text)

    @needs_git
    def test_refusals_before_anything_is_written(self):
        git(self.t, "init", "-q", "--bare", os.path.join(self.t, "bare.git"))
        git(os.path.join(self.t, "bare.git"), "config", "receive.autogc", "false")
        with self.assertRaises(initcfg.InitStop) as cm:
            self.init(os.path.join(self.t, "bare.git"))
        self.assertEqual(cm.exception.code, 2)
        os.makedirs(os.path.join(self.pai_home, "remotes", "practice.git"))
        d = self.folder()
        before = snapshot(self.t)
        with self.assertRaises(initcfg.InitStop) as cm:
            self.init(d)
        self.assertIn("already exists. Nothing was changed", str(cm.exception))
        self.assertEqual(snapshot(self.t), before)

    def test_api_key_file_goes_to_the_configuration_folder(self):
        cfg = os.path.join(self.t, "elsewhere", "c.toml")
        os.makedirs(os.path.dirname(cfg))
        Path(cfg).write_text('[projects.a]\nrepo = "%s/r"\nvault = "%s/v"\nmemory = "m"\ninbox = "i"\n' % (ABS, ABS))
        with mock.patch.dict(os.environ, {"PAI_CONFIG": cfg}):
            os.environ.pop("PAI_HOME")
            initcfg.api(argparse.Namespace(jev="file", config=None), out=lambda s: None, getkey=lambda: "sk-FAKE-2")
        self.assertTrue(os.path.isfile(os.path.join(self.home, ".config", "pai", "jev.env")))
        self.assertFalse(os.path.exists(os.path.join(self.t, "elsewhere", "jev.env")))


class SharedWriters(Sandbox):
    """R7-INIT-013: one writer for the core table and the round.toml table, used by init and (proposal) round new."""

    def test_core_project_states(self):
        repo, vault = self.folder("repo"), os.path.join(self.t, "vault")
        os.makedirs(os.path.join(vault, "Agent Inbox"))
        path = os.path.join(self.t, "cfg", "config.toml")
        r = initcfg.core_project(path, "practice", repo, vault, write=False)
        self.assertEqual(r["state"], "create")
        self.assertFalse(os.path.exists(path))
        self.assertEqual(initcfg.core_project(path, "practice", repo, vault, write=True)["state"], "create")
        self.assertEqual(initcfg.core_project(path, "practice", repo, vault, write=True)["state"], "ok")
        r = initcfg.core_project(path, "other", repo, vault, memory="Agent Inbox/R1", note="pai round new", write=True)
        self.assertEqual(r["state"], "add")
        text = Path(path).read_text()
        self.assertIn("# added by pai round new", text)
        self.assertEqual(sorted(tomllib.loads(text)["projects"]), ["other", "practice"])
        self.assertEqual(config.check_core(text), [])
        r = initcfg.core_project(path, "bad", repo, os.path.join(self.t, "nowhere"))
        self.assertEqual(r["state"], "problem")
        self.assertEqual(sorted(tomllib.loads(Path(path).read_text())["projects"]), ["other", "practice"])

    def test_round_project_states(self):
        path = os.path.join(self.t, "round.toml")
        kw = dict(vault=ABS + "/vault", search=ABS + "/code", base_branch="main", trusted_root=ABS + "/w/{round}",
                  work_root=ABS + "/c/{project}-{round}")
        r = initcfg.round_project(path, "a", origin_url="/abs/a.git", write=True, **kw)
        self.assertEqual(r["state"], "create")
        self.assertNotIn("core_config", Path(path).read_text().split("[project")[0].split("[pai]")[1])
        self.assertEqual(initcfg.round_project(path, "a", origin_url="/x", write=True, **kw)["state"], "ok")
        r = initcfg.round_project(path, "b", github="o/b", write=True, **kw)
        self.assertEqual(r["state"], "add")
        data = tomllib.loads(Path(path).read_text())
        self.assertEqual((data["project"]["b"].get("github"), data["project"]["b"].get("origin_url")), ("o/b", None))
        self.assertEqual(config.check_round(Path(path).read_text()), [])
        r = initcfg.round_project(path, "c", origin_url="/x", **dict(kw, base_branch="a..b"))
        self.assertEqual(r["state"], "problem")


class Discovery(Sandbox):
    """R7-INIT-011 (F19): the files are found without any variable, from the repository's Git configuration."""
    use_home = False

    @needs_git
    def test_pointers_from_main_clone_and_linked_worktree(self):
        d = initcfg.create_repo(self.folder())
        git(d, "config", "--local", "pai.config", "/abs/My Config/config.toml")
        git(d, "config", "--local", "pai.roundConfig", "/abs/round.toml")
        Path(d, "f").write_text("x")
        git(d, "add", "f")
        git(d, "commit", "-qm", "x")
        lane = os.path.join(self.work, "lane")
        git(d, "worktree", "add", "-q", lane)
        for where in (d, os.path.join(d, ".git"), lane):
            with self.subTest(where=where):
                self.assertEqual(config.git_pointers(where if os.path.isdir(where) else d),
                                 {"pai.config": "/abs/My Config/config.toml", "pai.roundconfig": "/abs/round.toml"})
        os.chdir(lane)
        self.assertEqual(config.config_path(), "/abs/My Config/config.toml")
        self.assertEqual(config.round_config_path()[0], "/abs/round.toml")
        os.chdir(self.t)
        self.assertEqual(config.git_pointers(), {})

    def test_pai_home_and_explicit_variables(self):
        h, r = os.path.join(self.t, "abs", "h"), os.path.join(self.t, "abs", "r")  # discover_env makes them absolute
        env = {"PAI_HOME": h}
        self.assertEqual(config.discover_env(self.t, env), {
            "PAI_CONFIG": (os.path.join(h, "config.toml"), "PAI_HOME"), "PAI_ROUND_HOME": (h, "PAI_HOME"),
            "PAI_WORKBENCH_HOME": (os.path.join(h, "workbench"), "PAI_HOME")})
        env = {"PAI_HOME": h, "PAI_CONFIG": os.path.join(self.t, "abs", "c.toml")}
        self.assertNotIn("PAI_CONFIG", config.discover_env(self.t, env))
        self.assertEqual(config.round_config_path(self.t, {"PAI_ROUND_HOME": r}),
                         (os.path.join(r, "round.toml"), "$PAI_ROUND_HOME"))

    def test_a_value_is_read_as_git_wrote_it(self):
        """git escapes every backslash, quoted or not: a Windows path is stored as C:\\\\x (written by hand: no git needed)."""
        d = self.folder()
        os.makedirs(os.path.join(d, ".git"))
        Path(d, ".git", "config").write_text(
            '[core]\n\tbare = false\n[pai]\n\tconfig = C:\\\\Users\\\\me\\\\core.toml\n'
            '\troundConfig = "C:\\\\My Files\\\\round.toml"\n\tworkbenchhome = /home/me/wb\n', encoding="utf-8", newline="\n")
        self.assertEqual(config.git_pointers(d), {"pai.config": "C:\\Users\\me\\core.toml",
                                                  "pai.roundconfig": "C:\\My Files\\round.toml",
                                                  "pai.workbenchhome": "/home/me/wb"})

    def test_a_checkout_without_its_file_reads_the_file_init_wrote(self):
        """Outside any repository, a checkout with no pai.local.toml reads ~/.config/pai/config.toml, where one-step
        init writes the core file for it, on Windows too (docs/INIT.md section 4, rule 5)."""
        if config.PACKAGED or os.path.exists(config.DEFAULT_CONFIG):
            self.skipTest("needs a checkout without its own pai.local.toml")
        for var in ("XDG_CONFIG_HOME", "LOCALAPPDATA"):
            os.environ.pop(var, None)
        core = os.path.join(self.home, ".config", "pai", "config.toml")
        os.makedirs(os.path.dirname(core))
        Path(core).write_text("", encoding="utf-8")
        os.chdir(self.t)
        for name in ("posix", "nt"):
            with self.subTest(os_name=name), mock.patch.object(config.os, "name", name):
                self.assertEqual(config.config_path(), core)

    @needs_git
    def test_fresh_home_defaults(self):
        d = self.folder()
        code, out = self.init(d)
        self.assertEqual(code, 0, out)
        if os.path.exists(config.DEFAULT_CONFIG) and not config.PACKAGED:
            self.skipTest("this checkout has its own pai.local.toml")
        core = os.path.join(self.home, ".config", "pai", "config.toml")
        self.assertTrue(os.path.isfile(core))
        self.assertTrue(os.path.isfile(os.path.join(self.home, ".config", "pai", "round.toml")))
        self.assertTrue(os.path.isfile(os.path.join(self.home, ".config", "pai-workbench", "projects", "practice.toml")))
        os.chdir(d)
        self.assertEqual(config.config_path(), core)  # found through pai.config, no variable set
        lines = []
        initcfg.where(out=lines.append)
        self.assertTrue(lines[0].endswith("(git config pai.config)"), lines)


class ApiKey(Sandbox):
    """A2: `pai init --api` records the place; the key goes only where the user chose and is never printed."""

    @needs_git
    def test_file_place(self):
        self.assertEqual(self.init(self.folder())[0], 0)
        core = os.path.join(self.pai_home, "config.toml")
        lines = []
        code = initcfg.api(argparse.Namespace(jev="file", config=None), out=lines.append, getkey=lambda: "sk-FAKE-123")
        self.assertEqual(code, 0)
        key_file = os.path.join(self.pai_home, "jev.env")
        self.assertIn("TYPESAFE_API_KEY=sk-FAKE-123", Path(key_file).read_text())
        if os.name != "nt":  # no 0o600 on Windows
            self.assertEqual(stat.S_IMODE(os.stat(key_file).st_mode), 0o600)
        self.assertNotIn("sk-FAKE", "\n".join(lines))
        self.assertEqual(tomllib.loads(Path(core).read_text())["secrets"]["jev"], "file")
        self.assertNotIn("sk-FAKE", Path(core).read_text())
        self.assertEqual(config.check_file("core", core), [])
        initcfg.api(argparse.Namespace(jev="none", config=None), out=lines.append)
        self.assertFalse(os.path.exists(key_file))
        self.assertEqual(tomllib.loads(Path(core).read_text())["secrets"]["jev"], "none")

    def test_secrets_table_added_when_missing(self):
        path = os.path.join(self.t, "c.toml")
        Path(path).write_text('[projects.a]\nrepo = "%s/r"\nvault = "%s/v"\nmemory = "m"\ninbox = "i"\n' % (ABS, ABS))
        initcfg.set_secret_place(path, "env")
        self.assertEqual(tomllib.loads(Path(path).read_text())["secrets"]["jev"], "env")

    def test_edit_prints_the_command(self):
        lines = []
        with mock.patch.dict(os.environ, {"EDITOR": "nano"}):
            initcfg.edit(argparse.Namespace(config="/abs/c.toml"), out=lines.append)
        self.assertEqual(lines[:2], ["/abs/c.toml", "open it with:  nano /abs/c.toml"])


class CommandLine(Sandbox):
    """pai/cli.py: which init runs."""

    def run_cli(self, *args):
        from pai import cli
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_older_form_needs_all_its_flags(self):
        code, _, err = self.run_cli("init", "flh", "--repo", self.t)
        self.assertEqual(code, 2)
        self.assertIn("--vault, --memory, --inbox", err)

    @needs_git
    def test_one_step_from_the_command_line(self):
        os.chdir(self.folder())
        code, out, err = self.run_cli("init", "--yes", "--name", "cli-demo", "--check", "test=true")
        self.assertEqual(code, 0, out + err)
        self.assertTrue(os.path.isfile(os.path.join(self.pai_home, "workbench", "projects", "cli-demo.toml")))
        code, out, err = self.run_cli("init", "--update", "--check", "test=make test")
        self.assertEqual(code, 0, out + err)
        wb = tomllib.loads(Path(self.pai_home, "workbench", "projects", "cli-demo.toml").read_text())
        self.assertEqual(wb["review"]["checks"]["test"], ["make", "test"])

    @needs_git
    def test_global_config_option_is_the_core_file(self):
        os.chdir(self.folder())
        cfg = os.path.join(self.t, "mine", "core.toml")
        code, out, err = self.run_cli("--config", cfg, "init", "--yes")
        self.assertEqual(code, 0, out + err)
        self.assertIn("practice", tomllib.loads(Path(cfg).read_text())["projects"])
        self.assertFalse(os.path.exists(os.path.join(self.pai_home, "config.toml")))
        self.assertEqual(config.git_pointers()["pai.config"], cfg)

    @needs_git
    def test_a_lane_does_not_change_the_keys_of_its_repository_and_where_says_they_are_not_followed(self):
        d = initcfg.create_repo(self.folder())
        os.chdir(d)
        self.assertEqual(self.run_cli("init", "--yes")[0], 0)
        before = config.git_pointers(d)
        self.assertIn("pai.config", before)
        config_file = Path(config.git_common_dir(d), "config")
        text = config_file.read_text()
        with mock.patch.dict(os.environ, {config.NO_POINTERS_VAR: config.git_common_dir(d)}):
            code, _, err = self.run_cli("init", "--yes", "--repo", d)
            self.assertEqual(code, 1)
            self.assertIn("running lane", err)
            lines = []
            self.assertEqual(initcfg.where(cwd=d, out=lines.append), 0)
            self.assertIn("not followed here", lines[-1])
        self.assertEqual(config_file.read_text(), text)
        lines = []
        initcfg.where(cwd=d, out=lines.append)
        self.assertNotIn("not followed here", "\n".join(lines))

    @needs_git
    def test_linked_worktree_exit_code(self):
        d = initcfg.create_repo(self.folder())
        Path(d, "f").write_text("x")
        git(d, "add", "f")
        git(d, "commit", "-qm", "x")
        lane = os.path.join(self.work, "lane")
        git(d, "worktree", "add", "-q", lane)
        os.chdir(lane)
        code, _, err = self.run_cli("init", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("linked worktree", err)



@needs_git
class Newbie(unittest.TestCase):
    """R7-INIT-012, R7-INIT-014: the newbie's path as real commands in a fresh HOME with no pai variable set:
    an empty folder -> `pai init --yes` -> `pai doctor PROJECT` passes -> `pai round new` previews from the generated
    round.toml (that last step needs the rules lane's origin_url support; skipped on a tree without it)."""

    def run_pai(self, cwd, *args, module=True):
        cmd = [sys.executable, "-B"] + (["-m", "pai"] if module else [str(ROOT / "bin" / "pai.py")]) + list(args)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": self.home, "USERPROFILE": self.home,
               "PYTHONPATH": str(ROOT),
               "LANG": "C.UTF-8", **GIT_ENV}
        return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8",  # pai writes
                              timeout=300)  # UTF-8 to a pipe on Windows (pai/__main__.py), not the locale code page

    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.t = os.path.realpath(self._t.name)
        self.home = os.path.join(self.t, "home")
        self.dir = os.path.join(self.t, "work", "practice")
        os.makedirs(self.home)
        os.makedirs(self.dir)
        if os.path.exists(config.DEFAULT_CONFIG) and not config.PACKAGED:
            self.skipTest("this checkout has its own pai.local.toml, which init would use")

    def test_empty_folder_to_round_preview(self):
        p = self.run_pai(self.dir, "init", "--yes")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("Next: pai doctor practice", p.stdout)
        p = self.run_pai(self.dir, "doctor", "practice", module=False)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("NO PROBLEMS FOUND", p.stdout)
        self.assertIn("ok       round configuration", p.stdout)
        p = self.run_pai(self.dir, "init", "--where")
        self.assertEqual([l.split()[0] for l in p.stdout.splitlines()], ["core", "round", "workbench"])
        self.assertTrue(all("(git config pai." in l for l in p.stdout.splitlines()), p.stdout)
        p = self.run_pai(self.t, "handoff", "list", "practice")  # outside the repository: core found by default place
        self.assertNotIn("no configuration", p.stderr)
        round_py = (ROOT / "swarm" / "round.py").read_text(encoding="utf-8")
        if 'pc.get("origin_url")' not in round_py:
            self.skipTest("pai round new here has no origin_url (F4, rules lane); the preview runs once it does")
        if os.name == "nt":  # pai round is a workbench command: native Windows answers with WINDOWS_NOTE (use WSL)
            self.skipTest("pai round needs the workbench, which native Windows does not run; the steps above ran")
        p = self.run_pai(self.dir, "round", "new", "practice", "R1-TEST", "--lane", "a", module=False)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("[projects.practice]: present", p.stdout)
        self.assertIn(os.path.join(self.t, "work", "practice-workers", "R1-TEST", "a"), p.stdout)



class ManualText(unittest.TestCase):
    """The manual init installs and doctor compares with is the same text (F12 render when this pai has it)."""

    def test_rendered_when_promptlib_can(self):
        from pai import promptlib
        seen = []

        def render(values, level=None, library=None):
            seen.append(values)
            return "manual for %s in %s\n" % (values["PROJECT"], values["VAULT"])
        with mock.patch.object(promptlib, "render_coordinator", render, create=True):
            self.assertEqual(initcfg.coordinator_text("p", "/abs/v"), "manual for p in /abs/v\n")
            self.assertEqual(initcfg.coordinator_text("p", "/abs/v"), initcfg.coordinator_text("p", "/abs/v"))
        self.assertEqual(seen[0]["RUN_ID"], initcfg.NO_ROUND_YET)
        raw = (ROOT / "pai" / "prompts" / "COORDINATOR.md").read_text(encoding="utf-8")
        self.assertEqual(initcfg.coordinator_text(), raw)

    def test_doctor_reports_stale_tracked_and_leaked(self):
        from pai import doctor
        with tempfile.TemporaryDirectory() as t:
            Path(t, "CLAUDE.local.md").write_text("x")
            for st, want in (({"installed": True}, "ok       p: mastermind manual installed"),
                             ({"installed": True, "stale": True}, "is older than this pai's"),
                             ({"installed": True, "tracked": True}, "is tracked by git"),
                             ({"installed": True, "leaked": ["/w/a"]}, "also in lane worktrees: /w/a"),
                             ({"installed": False}, "info     p: no mastermind manual"),
                             ({"damaged": True}, "PROBLEM  p: the mastermind manual block")):
                fake = types.SimpleNamespace(status=lambda repo, text, st=st: st)
                r = doctor.Report()
                with manual_module(fake):
                    doctor.check_manual(r, "p", t, "/abs/v")
                with self.subTest(st=st):
                    self.assertTrue(any(want in l for l in r.lines), r.lines)


class CoreRefusesAWrongField(unittest.TestCase):
    """A3: every core command that loads a project refuses while its table has a wrong field."""

    def test_load_refuses_and_names_the_line(self):
        with tempfile.TemporaryDirectory() as t:
            os.makedirs(os.path.join(t, "repo"))
            os.makedirs(os.path.join(t, "vault", "Agent Inbox"))
            path = os.path.join(t, "c.toml")
            base = ('[projects.a]\nrepo = %s\nvault = %s\nmemory = "PAI/memory"\ninbox = "Agent Inbox"\n'
                    % (initcfg._q(os.path.join(t, "repo")), initcfg._q(os.path.join(t, "vault"))))  # TOML-quoted: a Windows path has backslashes
            Path(path).write_text(base + "budget_char = 3\n[projects.b]\nrepo = \"rel\"\n")
            with self.assertRaises(config.ConfigError) as cm:
                config.load("a", path)
            self.assertIn("c.toml line 6: projects.a.budget_char: unknown field", str(cm.exception))
            self.assertNotIn("projects.b", str(cm.exception))  # another project's mistake is doctor's
            Path(path).write_text(base + "[projects.b]\nrepo = \"rel\"\n")
            self.assertEqual(config.load("a", path).key, "a")


if __name__ == "__main__":
    unittest.main()
