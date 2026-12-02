"""The mastermind manual in the main clone's CLAUDE.local.md (R7-AGT-012, owner decision P-D4 = A).

`pai init` calls install() so a fresh agent opened in the main clone already knows the mastermind's way of
working (A10, A11). The manual goes into ONE managed block of CLAUDE.local.md at the root of the main clone:

    <!-- pai-mastermind/1 begin sha256=... bytes=... (...) -->
    ...the manual...
    <!-- pai-mastermind/1 end -->

Everything outside the block is the owner's and is never touched. Why this file and not AGENTS.md: a lane's
worktree is the same repository, so anything in AGENTS.md is read by every worker too ("you are the
mastermind" would reach them). CLAUDE.local.md is not tracked by git and Claude Code reads it only in the
directory it lives in, so a lane worktree does not have it. Hence the three rules this module enforces:

  - preview by default (write=False writes nothing, not even the exclude line);
  - `/CLAUDE.local.md` goes into the shared info/exclude BEFORE the file exists, and a tracked
    CLAUDE.local.md is refused (git must never see the manual);
  - a linked worktree (git-dir differs from common-dir) is refused: the manual never enters a lane.

Without a CLAUDE.md the file starts with `@AGENTS.md` (A2 R-1: Claude Code reads AGENTS.md only when there
is no CLAUDE.md / CLAUDE.local.md; a CLAUDE.local.md alone would switch that fallback off).

Core module: standard library only, and no process is started (pai/ has none; the checks read .git by hand). Interface (LANES.toml v4, init calls it):
    install(repo_root, coordinator_text, *, write=False) -> dict
    status(repo_root, coordinator_text=None) -> dict      (None: compare with the packaged COORDINATOR.md)
"""
import difflib
import fnmatch
import hashlib
import os
import re
import struct

FORMAT = "pai-mastermind/1"
FILE = "CLAUDE.local.md"
IMPORT_LINE = "@AGENTS.md"
BEGIN_FMT = ("<!-- pai-mastermind/1 begin sha256=%s bytes=%d (written by `pai init`; the manual for the mastermind "
             "of this main clone, never for a lane worker; edits inside the block are overwritten, text outside is yours) -->")
BEGIN_RE = re.compile(r"^<!-- pai-mastermind/1 begin sha256=([0-9a-f]{64}) bytes=(\d+)\b[^>]*-->[ \t]*\r?$", re.M)
END = "<!-- pai-mastermind/1 end -->"
END_RE = re.compile(r"^<!-- pai-mastermind/1 end -->[ \t]*\r?$", re.M)
MARK_RE = re.compile(r"<!--\s*pai-mastermind/\d+\b")
EXCLUDE_WHY = "the mastermind manual of the main clone, never committed, never in a lane (R7-AGT-012)"


class MastermindError(Exception):
    """Refused; nothing was written."""


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _repo(repo_root):
    """(root, git_dir, common_dir) of the main clone; MastermindError for a non-repo, a subdirectory or a linked
    worktree. Read from the files: `.git` is a directory (main clone), or a file `gitdir: PATH` whose directory has a
    `commondir` file (a linked worktree: git-dir differs from common-dir) or not (a submodule: its own repository)."""
    if not os.path.isdir(repo_root):
        raise MastermindError("%s is not a directory" % repo_root)
    root = os.path.realpath(repo_root)
    dot = os.path.join(root, ".git")
    if os.path.isdir(dot):
        return root, dot, dot
    if os.path.isfile(dot):
        m = re.match(r"gitdir:\s*(.+)", _read(dot).strip())
        gdir = os.path.realpath(os.path.join(root, m.group(1).strip())) if m else None
        if gdir and os.path.isfile(os.path.join(gdir, "commondir")):
            cdir = os.path.realpath(os.path.join(gdir, _read(os.path.join(gdir, "commondir")).strip()))
            raise MastermindError("%s is a linked worktree (git-dir differs from common-dir): the mastermind manual "
                                  "never goes into a lane; run this in the main clone (%s)"
                                  % (repo_root, os.path.dirname(cdir)))
        if gdir and os.path.isdir(gdir):
            return root, gdir, gdir
        raise MastermindError("%s has a .git file that does not name a git directory" % repo_root)
    up = root
    while os.path.dirname(up) != up:
        up = os.path.dirname(up)
        if os.path.exists(os.path.join(up, ".git")):
            raise MastermindError("%s is not the root of its repository (root: %s); pass the root" % (repo_root, up))
    raise MastermindError("%s is not a git repository" % repo_root)


def _read(path):
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        return f.read()


def _split(text):
    """(before, block_body, after, recorded_sha, recorded_bytes) around the managed block; block parts are None
    when there is none. A begin without its end, a second block or a stray marker is an error (no guessing)."""
    begins, ends = list(BEGIN_RE.finditer(text)), list(END_RE.finditer(text))
    if not begins and not ends:
        if MARK_RE.search(text):
            raise MastermindError("%s has a pai-mastermind marker that is not a valid block; fix or remove it by hand" % FILE)
        return text, None, "", None, None
    if len(begins) != 1 or len(ends) != 1 or ends[0].start() < begins[0].end():
        raise MastermindError("%s has a damaged pai-mastermind block (%d begin, %d end); fix it by hand, nothing written"
                              % (FILE, len(begins), len(ends)))
    b, e = begins[0], ends[0]
    body = text[b.end():e.start()].strip("\n")
    return text[:b.start()], body, text[e.end():], b.group(1), int(b.group(2))


def _ignored_by(path):
    """True / False when the last plain pattern line of the ignore file PATH (no inner `/`) that matches CLAUDE.local.md
    at the root ignores / un-ignores it (`!`); None when no line matches."""
    if not os.path.isfile(path):
        return None
    hit = None
    for raw in _read(path).splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        neg = line.startswith("!")
        pat = line.lstrip("!").lstrip("/").rstrip()
        if "/" in pat or not fnmatch.fnmatchcase(FILE, pat):
            continue
        hit = not neg
    return hit


def _exclude_present(root, cdir):
    """.gitignore beats info/exclude in git's order, so an un-ignoring `!CLAUDE.local.md` there is not hidden by our line."""
    for path in (os.path.join(root, ".gitignore"), os.path.join(cdir, "info", "exclude")):
        r = _ignored_by(path)
        if r is not None:
            return r
    return False


def _add_exclude(cdir):
    path = os.path.join(cdir, "info", "exclude")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    old = _read(path) if os.path.exists(path) else ""
    with open(path, "a", encoding="utf-8", newline="") as f:
        f.write(("" if not old or old.endswith("\n") else "\n") + "# pai: %s\n/%s\n" % (EXCLUDE_WHY, FILE))
        f.flush()
        os.fsync(f.fileno())


def _tracked(cdir):
    """True when git's index lists CLAUDE.local.md at the root. Reads index versions 2 and 3; for version 4
    (prefix-compressed paths) a plain search for the name decides, which can only err towards `tracked`."""
    path = os.path.join(cdir, "index")
    if not os.path.isfile(path):
        return False
    with open(path, "rb") as f:
        data = f.read()
    name = FILE.encode()
    if len(data) < 12 or data[:4] != b"DIRC":
        return name + b"\0" in data
    version, count = struct.unpack(">II", data[4:12])
    if version not in (2, 3):
        return name + b"\0" in data
    i = 12
    for _ in range(count):
        if i + 62 > len(data):
            break
        flags = struct.unpack(">H", data[i + 60:i + 62])[0]
        j = i + 62 + (2 if version == 3 and flags & 0x4000 else 0)
        end = data.index(b"\0", j)
        if data[j:end] == name:
            return True
        i += ((end - i + 8) // 8) * 8   # entry = 62 + path + NUL, padded to a multiple of 8
    return False


def _worktrees(cdir):
    """Paths of the linked worktrees: each `<common>/worktrees/NAME/gitdir` names that worktree's `.git` file."""
    base = os.path.join(cdir, "worktrees")
    out = []
    if os.path.isdir(base):
        for n in sorted(os.listdir(base)):
            g = os.path.join(base, n, "gitdir")
            if os.path.isfile(g):
                out.append(os.path.normpath(os.path.dirname(_read(g).strip())))  # git writes C:/x on Windows
    return out


def _has_claude_md(root):
    """Claude Code reads CLAUDE.md or .claude/CLAUDE.md (a dangling symlink counts: the owner put it there)."""
    return any(os.path.lexists(os.path.join(root, n)) for n in ("CLAUDE.md", os.path.join(".claude", "CLAUDE.md")))


def _compose(old, coordinator_text, has_claude_md):
    """The new file text, from the old one: block replaced in place (or appended), import line first when needed."""
    text = coordinator_text.strip("\n") + "\n"
    block = "%s\n%s%s\n" % (BEGIN_FMT % (_sha(text), len(text.encode("utf-8"))), text, END)
    before, body, after, _, _ = _split(old)
    if body is None:
        new = old
        if new and not new.endswith("\n"):
            new += "\n"
        new = new + ("\n" if new.strip() else "") + block
    else:
        rest = after.lstrip("\n")
        new = before + block + ("\n" + rest if rest.strip() else "")
    if not has_claude_md and not re.search(r"^%s[ \t]*\r?$" % re.escape(IMPORT_LINE), new, re.M):
        new = IMPORT_LINE + "\n\n" + new  # A2 R-1: keep the AGENTS.md fallback alive
    return new


def install(repo_root, coordinator_text, *, write=False):
    """Preview (default) or write the manual block into CLAUDE.local.md of the main clone at REPO_ROOT.

    Returns a dict: ok, action (create | update | unchanged), written, path, import_line (True: `@AGENTS.md`
    is, or would be, the first line because there is no CLAUDE.md), exclude (already | will-add | added),
    sha256 / bytes of the manual, diff (unified, old -> new), new (the whole new file). Raises MastermindError
    for a linked worktree, a non-repo, a tracked CLAUDE.local.md, a symlink, a damaged block, or a manual that
    itself contains a pai-mastermind marker."""
    if not isinstance(coordinator_text, str) or not coordinator_text.strip():
        raise MastermindError("the manual text is empty")
    if MARK_RE.search(coordinator_text):
        raise MastermindError("the manual text contains a pai-mastermind marker; refusing to nest blocks")
    root, _, cdir = _repo(repo_root)
    path = os.path.join(root, FILE)
    if os.path.islink(path):
        raise MastermindError("%s is a symbolic link; nothing written" % path)
    if _tracked(cdir):
        raise MastermindError("%s is tracked by git: the manual would be committed and reach every lane; "
                              "`git rm --cached %s` first (a human step), nothing written" % (FILE, FILE))
    if _ignored_by(os.path.join(root, ".gitignore")) is False:
        raise MastermindError(".gitignore un-ignores %s (a `!%s` line): git would see the manual; remove that line, nothing written"
                              % (FILE, FILE))
    old = _read(path) if os.path.exists(path) else ""
    has_claude_md = _has_claude_md(root)
    new = _compose(old, coordinator_text, has_claude_md)
    text = coordinator_text.strip("\n") + "\n"
    exclude = "already" if _exclude_present(root, cdir) else "will-add"
    action = "create" if not os.path.exists(path) else ("unchanged" if new == old else "update")
    res = {"ok": True, "format": FORMAT, "path": path, "action": action, "written": False, "exclude": exclude,
           "import_line": not has_claude_md, "sha256": _sha(text), "bytes": len(text.encode("utf-8")),
           "new": new, "diff": "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                                            FILE + " (now)", FILE + " (new)"))}
    if not write:
        return res
    if exclude == "will-add":
        _add_exclude(cdir)  # before the file exists: there is no moment git could see it
        res["exclude"] = "added"
    if action != "unchanged":
        tmp = path + ".pai-%d.tmp" % os.getpid()
        with open(tmp, "wb") as f:
            f.write(new.encode("utf-8"))
        os.replace(tmp, path)
        res["written"] = True
    if not _exclude_present(root, cdir):
        raise MastermindError("%s is not excluded after the write (a .gitignore rule un-ignores it?)" % FILE)
    return res


def status(repo_root, coordinator_text=None):
    """Report on the main clone's manual: installed, stale (block text differs from COORDINATOR.md, the packaged
    one unless COORDINATOR_TEXT is given), damaged, excluded, tracked, and the linked worktrees that carry a
    pai-mastermind block (`leaked`, must be empty). Never writes."""
    root, _, cdir = _repo(repo_root)
    path = os.path.join(root, FILE)
    res = {"format": FORMAT, "path": path, "installed": False, "stale": None, "damaged": None, "excluded": _exclude_present(root, cdir),
           "tracked": _tracked(cdir), "import_line": False, "has_claude_md": _has_claude_md(root),
           "block_sha256": None, "expected_sha256": None, "leaked": [], "ok": True, "problems": []}
    if coordinator_text is None:
        src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompts", "COORDINATOR.md")
        coordinator_text = _read(src) if os.path.exists(src) else None
    if coordinator_text is not None:
        res["expected_sha256"] = _sha(coordinator_text.strip("\n") + "\n")
    if os.path.exists(path):
        text = _read(path)
        res["import_line"] = bool(re.search(r"^%s[ \t]*\r?$" % re.escape(IMPORT_LINE), text, re.M))
        try:
            _, body, _, rec, nbytes = _split(text)
        except MastermindError as e:
            res["damaged"] = str(e)
            body = None
        if body is not None:
            actual = _sha(body.replace("\r\n", "\n").strip("\n") + "\n")
            res["installed"] = True
            res["block_sha256"] = rec
            if actual != rec:
                res["damaged"] = "the block text was edited by hand (its sha256 differs from the one in its marker)"
            if res["expected_sha256"]:
                res["stale"] = actual != res["expected_sha256"]
    for wt in _worktrees(cdir):
        lp = os.path.join(wt, FILE)
        if os.path.isfile(lp) and MARK_RE.search(_read(lp)):
            res["leaked"].append(lp)
    if res["leaked"]:
        res["problems"].append("the manual is in %d lane worktree(s): remove the block there" % len(res["leaked"]))
    if res["tracked"]:
        res["problems"].append("%s is tracked by git" % FILE)
    if res["installed"] and not res["excluded"]:
        res["problems"].append("%s is not excluded: git can see it" % FILE)
    if res["installed"] and not res["has_claude_md"] and not res["import_line"]:
        res["problems"].append("no CLAUDE.md and no %s line: Claude Code will not read AGENTS.md" % IMPORT_LINE)
    if res["damaged"]:
        res["problems"].append(res["damaged"])
    res["ok"] = not res["problems"]
    return res


# -- command line (R7-AGT-016) -----------------------------------------------------------------
def main(argv=None):
    """`python3 -B -m pai.mastermind_local --status REPO [--text FILE] [--json]`: is the manual installed, is it
    stale (against the packaged COORDINATOR.md, or against FILE: the rendered manual), does it leak into a lane.
    Read only. Exit 0 = nothing wrong (a manual that is not installed is reported, not an error); 1 = a problem
    (stale, damaged, tracked, not excluded, leaked); 2 = usage or not a main clone."""
    import argparse
    import json
    import sys
    ap = argparse.ArgumentParser(prog="python3 -B -m pai.mastermind_local", description=main.__doc__.split("\n\n")[0])
    ap.add_argument("--status", metavar="REPO", required=True, help="the main clone to look at")
    ap.add_argument("--text", metavar="FILE", help="compare with this manual text (the rendered one) instead of the packaged COORDINATOR.md")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        text = _read(a.text) if a.text else None
        s = status(a.status, text)
    except (MastermindError, OSError) as e:
        print("pai.mastermind_local: %s" % e, file=sys.stderr)
        return 2
    stale = bool(s["stale"])
    problems = list(s["problems"]) + (["the installed manual is not the current one: run `pai init` again (or install() with the rendered text)"] if stale else [])
    if a.json:
        print(json.dumps(dict(s, stale=s["stale"], problems=problems, ok=not problems), indent=1))
    else:
        print("manual     %s" % ("installed (sha256 %s)" % s["block_sha256"][:12] if s["installed"] else "not installed"))
        print("current    %s" % ("n/a" if s["stale"] is None else ("no: older than %s" % ("the given text" if a.text else "COORDINATOR.md") if stale else "yes")))
        print("file       %s (excluded: %s, tracked: %s)" % (s["path"], s["excluded"], s["tracked"]))
        print("lanes      %s" % ("the manual is in: " + ", ".join(s["leaked"]) if s["leaked"] else "no lane has it"))
        for p in problems:
            print("PROBLEM    %s" % p)
    return 1 if problems else 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
