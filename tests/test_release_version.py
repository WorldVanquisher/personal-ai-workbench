"""The version in pai/__init__.py is the one every install line names, and RELEASE_NOTES.md opens with it."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES = ["INSTALL.md", "QUICKSTART.md", "QUICKSTART.zh-CN.md", "README.md", "README.zh-CN.md", "SESSION_START.md",
         "docs/FIRST-USE.md", "docs/FIRST-USE.zh-CN.md"]
# pai-workbench-1.2.3 (archive names, folders), @v1.2.3 (uv), tag/v1.2.3 (release page), `pai 1.2.3` and "# pai 1.2.3" (the --version answer)
FORMS = [r"pai-workbench-(\d+\.\d+\.\d+)", r"@v(\d+\.\d+\.\d+)", r"tag/v(\d+\.\d+\.\d+)", r"# pai (\d+\.\d+\.\d+)", r"`pai (\d+\.\d+\.\d+)`"]  # --version answers


def read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


def version():
    return re.search(r'^__version__ = "([^"]+)"', read("pai/__init__.py"), re.M).group(1)


class ReleaseVersion(unittest.TestCase):
    def test_every_install_line_names_the_current_version(self):
        v, seen = version(), 0
        for name in FILES:
            # a line about upgrading names an older example version on purpose (`@v0.4.1`)
            lines = [x for x in read(name).splitlines() if "new version" not in x and "新版本" not in x]
            for form in FORMS:
                for m in re.finditer(form, "\n".join(lines)):
                    seen += 1
                    self.assertEqual(m.group(1), v, "%s: %r" % (name, m.group(0)))
        self.assertGreater(seen, 40)  # the patterns still find the install lines

    def test_release_notes_open_with_the_current_version(self):
        # PAIR40: changes not released yet go under `## Unreleased` above it
        first = re.search(r"^## (?!Unreleased$)(\S+)", read("RELEASE_NOTES.md"), re.M).group(1)
        self.assertEqual(first, version())


if __name__ == "__main__":
    unittest.main()
