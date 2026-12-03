"""R7 fix lane, release and docs part: the bundle carries the documents the program points at
(F11), `pai --help` lists every command and tells the two init / two doctor apart, and a bundled
manual links only what is bundled (doc_check). The status/logs/next part is in
swarm/tests/test_fix_status_logs.py. Synthetic data only."""
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "pai"))

import build_bundle  # noqa: E402
import doc_check  # noqa: E402
from pai import launch  # noqa: E402


def pai_help():
    p = subprocess.run([sys.executable, "-B", str(ROOT / "bin" / "pai.py"), "--help"], capture_output=True, text=True,
                       cwd=str(ROOT), stdin=subprocess.DEVNULL, timeout=60)
    assert p.returncode == 0, p.stderr
    return p.stdout


class Bundle(unittest.TestCase):
    def test_the_documents_the_program_points_at_are_in_the_bundle(self):  # F11
        with tempfile.TemporaryDirectory() as tmp:
            res, version, _ = build_bundle.build(str(ROOT), tmp, 0)
            with tarfile.open(res["tar.gz"][0]) as t:
                files = {m.name.split("/", 1)[1]: t.extractfile(m).read().decode("utf-8", "replace")
                         for m in t.getmembers() if m.isfile()}
        for doc in ("docs/ROUND.md", "docs/HANDOFF-V2.md", "docs/LANES.md"):
            self.assertIn(doc, files)
            self.assertIsNone(build_bundle.DEV_PATH.search(files[doc]), "no machine path in %s" % doc)
        # what pai names in its own help and templates really ships
        named = set()
        for rel in ("swarm/round.py", "pai/prompts/checkpoint.md", "pai/templates/handoff.md"):
            named |= set(re.findall(r"docs/[A-Z0-9-]+\.md", files[rel]))
        self.assertTrue({"docs/ROUND.md", "docs/HANDOFF-V2.md"} <= named, named)
        self.assertEqual(sorted(d for d in named if d not in files), [], "named by the program, absent from the archive")

    def test_a_bundle_without_them_is_refused(self):
        for gone in build_bundle.POINTED_AT:
            entries = [e for e in build_bundle.read_allowlist(str(ROOT)) if e != gone]
            with self.assertRaisesRegex(build_bundle.BuildError, gone.replace(".", r"\.")):
                build_bundle.check_pointed_at(entries)
        build_bundle.check_pointed_at(build_bundle.read_allowlist(str(ROOT)))


@unittest.skipIf(os.name == "nt", "native Windows prints a short note, not the workbench command list")
class Help(unittest.TestCase):
    @staticmethod
    def listed(text):
        """The command names of the workbench part of `pai --help` (first-use, later, registered)."""
        block = text.split("workbench commands (`pai COMMAND --help`):", 1)[1].split("\ntwo `pai init`", 1)[0]
        names = set()
        for line in block.splitlines():
            line = line.strip()
            if not line or line.endswith(":"):
                continue
            while re.search(r"\([^()]*\)", line):
                line = re.sub(r"\([^()]*\)", "", line)
            names |= {w for w in re.split(r"[\s,]+", line) if re.fullmatch(r"[a-z][a-z-]*", w)}
        return names

    def test_help_lists_every_command_there_is(self):
        text = pai_help()
        registry = launch.registered(str(ROOT / "swarm"))
        self.assertTrue({"agents", "round"} <= registry)
        want = (launch.WORKBENCH - {"init", "doctor"}) | {"init", "doctor", "edit"} | registry
        self.assertEqual(self.listed(text), want, "help lists exactly the workbench commands, the registry and the editor")
        # PAI's own commands come from argparse, which lists them itself
        core = re.search(r"\{([a-z,-]+)\}", text).group(1).split(",")
        self.assertEqual(set(core), {"init", "doctor", "install", "check", "context", "handoff", "vault", "secrets",
                                     "prompt", "queue"})
        for name in core:
            self.assertRegex(text, r"\n    %s +\S" % name, "argparse describes %s" % name)

    def test_a_new_registry_line_shows_up_in_help(self):
        real = launch.registered
        try:
            launch.registered = lambda d=None: {"round", "zed"}
            self.assertEqual(launch._more(), "    zed (`pai COMMAND --help`)\n")
        finally:
            launch.registered = real

    def test_the_two_inits_and_the_two_doctors_get_a_line_each(self):  # newcomer 3
        tail = pai_help().split("two `pai init`", 1)[1]
        for pattern in (r"pai init {2,}\S", r"pai init PROJECT --vault", r"pai doctor {2,}\S", r"pai doctor PROJECT"):
            self.assertEqual(sum(1 for l in tail.splitlines()[:8] if re.match(pattern, l.strip())), 1, pattern)
        self.assertIn("workbench", tail.split("pai init PROJECT")[0])
        self.assertIn("PAI's own", tail)


class Links(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pai-fix-links-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = Path(self.tmp)

    def tree(self, allowlist, files):
        (self.root / "release").mkdir()
        (self.root / "release" / "allowlist.txt").write_text("# bundle\n" + "\n".join(allowlist) + "\n")
        for rel, text in files.items():
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.root / rel).write_text(text)

    def check(self, rel):
        return doc_check.check_file(str(self.root / rel), str(self.root), doc_check.Pai(str(self.root)))[0]

    def test_a_bundled_manual_may_not_link_a_file_outside_the_bundle(self):  # newcomer 3
        self.tree(["docs/A.md", "docs/B.md"], {
            "docs/A.md": "# A\n\n[b](B.md) [c](C.md) [web](https://github.com/o/r/blob/v1/docs/C.md) "
                         "[d](../examples/x/) [e](B.md#b)\n\n```\n[not a link](Z.md)\n```\n",
            "docs/B.md": "# B\n", "docs/C.md": "# C\n", "examples/x/README.md": "# x\n"})
        problems = self.check("docs/A.md")
        self.assertEqual(len(problems), 2, problems)
        self.assertIn("link C.md names docs/C.md, which is not in the release bundle", problems[0])
        self.assertIn("link ../examples/x/ names examples/x", problems[1])

    def test_a_folder_with_packaged_files_is_fine_and_unbundled_manuals_are_not_held_to_it(self):
        self.tree(["docs/A.md", "examples/x/README.md"], {
            "docs/A.md": "# A\n\n[d](../examples/x/)\n", "examples/x/README.md": "# x\n",
            "docs/0.5.0/DRAFT.md": "# draft\n\n[a](../C.md)\n", "docs/C.md": "# C\n"})
        self.assertEqual(self.check("docs/A.md"), [])
        self.assertEqual(self.check("docs/0.5.0/DRAFT.md"), [], "not packaged: the rule does not apply")

    def test_missing_files_and_anchors_are_still_reported_as_before(self):
        self.tree(["docs/A.md", "docs/B.md"], {"docs/A.md": "# A\n\n[x](Nope.md) [y](B.md#nope)\n", "docs/B.md": "# B\n"})
        problems = self.check("docs/A.md")
        self.assertEqual(len(problems), 2)
        self.assertIn("broken link", problems[0])
        self.assertIn("broken anchor", problems[1])

    def test_without_an_allowlist_nothing_is_bundled(self):
        (self.root / "docs").mkdir()
        (self.root / "docs" / "A.md").write_text("# A\n\n[b](B.md)\n")
        (self.root / "docs" / "B.md").write_text("# B\n")
        self.assertEqual(self.check("docs/A.md"), [])

    @unittest.skipIf(os.name == "nt", "doc_check runs on Linux in CI: the workbench commands it checks are not on native Windows")
    def test_the_real_manuals_link_only_what_ships(self):
        p = subprocess.run([sys.executable, "-B", str(ROOT / "tools" / "doc_check.py")], capture_output=True, text=True,
                           cwd=str(ROOT), timeout=300)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertNotIn("not in the release bundle", p.stdout)


if __name__ == "__main__":
    unittest.main()
