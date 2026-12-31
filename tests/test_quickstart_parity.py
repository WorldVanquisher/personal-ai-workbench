"""QUICKSTART.md and QUICKSTART.zh-CN.md hold the same commands, the archive install (for a reader without
uv) is there in both, and a first `pai run` names --workers 1 (without it pai plans a second, task-less lane)."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


def blocks(name):
    text = read(name)
    return [b.strip("\n") for b in re.findall(r"```sh\n(.*?)```", text, re.S)]


def commands(block):
    return [c for c in (line.split("  #")[0].rstrip() for line in block.splitlines()) if c.strip()]


class QuickstartParity(unittest.TestCase):
    def test_same_commands_in_both_languages(self):
        en, zh = blocks("QUICKSTART.md"), blocks("QUICKSTART.zh-CN.md")
        self.assertEqual([commands(b) for b in en], [commands(b) for b in zh])

    def test_inline_pai_commands_agree(self):
        # commands written in running text (the scripted `pai init --yes ...`, `pai cleanup ...`), not in a block
        def inline(name):
            text = re.sub(r"```.*?```", "", read(name), flags=re.S)
            return sorted(set(" ".join(c.split()) for c in re.findall(r"`(pai [^`]+)`", text)))
        en, zh = inline("QUICKSTART.md"), inline("QUICKSTART.zh-CN.md")
        self.assertIn("pai cleanup --apply --stop-running", en)
        self.assertEqual(en, zh)

    def test_archive_install_without_uv(self):
        version = re.search(r'__version__ = "([^"]+)"', read(os.path.join("pai", "__init__.py"))).group(1)
        for name in ("QUICKSTART.md", "QUICKSTART.zh-CN.md"):
            archive = [commands(b) for b in blocks(name) if "bin/pai install" in b]
            self.assertEqual(len(archive), 1, name)
            self.assertEqual(archive[0][0], "sha256sum -c pai-workbench-%s.tar.gz.sha256" % version, name)
            self.assertIn("pai-workbench-%s/bin/pai install" % version, archive[0], name)

    def test_first_run_names_one_worker(self):
        for name in ("QUICKSTART.md", "QUICKSTART.zh-CN.md", "README.md", "README.zh-CN.md"):
            text = read(name)
            self.assertIn("pai run --workers 1 --dry-run", text, name)
            self.assertNotRegex(text, r"(?m)^pai run --dry-run\b", name)

    def test_first_task_says_who_commits(self):
        # the guard refuses git writes in a lane, so a finished worker leaves its work uncommitted and `pai pr plan a`
        # is BLOCKED until the reader commits it; a cold-start walk-through of the first task hit this
        for name in ("QUICKSTART.md", "QUICKSTART.zh-CN.md"):
            text = read(name)
            self.assertIn("git -C WORKTREE add -A", text, name)
            self.assertIn("git -C WORKTREE commit -m", text, name)


if __name__ == "__main__":
    unittest.main()
