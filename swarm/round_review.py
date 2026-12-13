"""pai round review-input: the read-only input of a review lane, built from a finished lane's patches.

    pai round review-input LANE REVLANE [--round-file ROUND.json] [--spec FILE] [--write]

A lane that leaves patches (patches/1.patch, 2.patch, ... plus commit-messages/N.txt in its handoff folder; it does
not commit) is reviewed by another lane that must see the lane's OUTPUT and the task, not the lane's own account of it.
This command builds that input in <REVLANE work folder>/input:

  tree/             the code as it is after the patches: `git archive BASE` with every patch applied in order
  lane.diff         the one diff from BASE to tree/
  lane-commits.txt  commit-messages/N.txt, one block per patch, in order (no hashes: nothing was committed)
  patches/          the numbered patches
  proposals/        the lane's proposals/ (only when it has some)
  spec.md           the lane's own block of the rendered round prompt (the task), or --spec FILE
  INPUT.md          what is in the folder and what was left out on purpose

Left out on purpose (the review must stand on the code and the task, not on the lane's claims): RESULTS.md,
DECISIONS.md, HANDOFF.md, NEXT-PR.md, evidence/, checkpoint folders, NOTES-FOR-*, STATUS.md / RESTART.md, the lane's
queue and its own input folder. The output lists the ones present. Add one by hand if a review needs it.

Nothing in the Git repository is changed: no branch, no commit, no change in any worktree. The patches are applied
on an exported copy of the base. Without --write the same checks run on a scratch copy and nothing is kept.
Refused, with the reason, and nothing written: the lane has no DONE; the patch numbers have a gap or a patch has no
commit message; a patch does not apply to the base; a patch names a path that is absolute or has `..`, or creates a
symlink; the patched tree differs from the lane's worktree (the files are listed: a change the patches miss, or
a file they add that the worktree lacks); the target input/ exists; REVLANE is not in the round or is LANE.
The result is built under a temporary name beside the target, made read-only, then renamed: a failure leaves no
half folder. Standard library only; no network.
"""
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile

import gitprep
import round as rnd
import round_prompt

LEFT_OUT = [
    ("RESULTS.md", "the lane's own summary of what it achieved: a claim, not evidence"),
    ("DECISIONS.md", "the lane's own reasons: a review should judge the result without being told why it is fine"),
    ("HANDOFF.md / cp-*/", "checkpoint handoffs: the lane's account again"),
    ("NEXT-PR.md", "the lane's own PR text and commit plan"),
    ("evidence/", "the lane's own command output: the reviewer runs checks itself"),
    ("NOTES-FOR-*.md", "messages between lanes and the mastermind"),
    ("STATUS.md, RESTART.md, queue", "the lane's progress records in its work folder"),
    ("the lane's own input/ folder", "collector scripts and memos for the lane, not for the review"),
]
ENV_DROP = "GIT_"
PATCH_RE = re.compile(r"^(\d+)(?:-.*)?\.patch$")
NAME_LINE = re.compile(r"^(?:diff --git |--- |\+\+\+ |rename (?:from|to) |copy (?:from|to) )(.*)$")
BAD_MODE = re.compile(r"^(?:new file mode|new mode|old mode|deleted file mode) 120000|^index \S+ 120000")


def refuse(msg):
    return rnd.RoundError("REFUSED: " + msg)


def git_env(cwd=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(ENV_DROP)}
    env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
    if cwd:
        env["GIT_CEILING_DIRECTORIES"] = os.path.dirname(cwd)  # never find a repository above the copy
    return env


def numbered_patches(handoff):
    """[(n, path)] of patches/*.patch; refuses a gap, a duplicate or a name without a number."""
    pdir = os.path.join(handoff, "patches")
    if os.path.islink(pdir) or not os.path.isdir(pdir):
        raise refuse("%s has no patches/ folder: a lane with no patch has nothing to review" % handoff)
    found = {}
    for name in sorted(os.listdir(pdir)):
        p = os.path.join(pdir, name)
        if not name.endswith(".patch"):
            continue
        m = PATCH_RE.match(name)
        if not m:
            raise refuse("patches/%s has no number in front (use 1.patch, 2.patch, ...)" % name)
        if os.path.islink(p) or not os.path.isfile(p):
            raise refuse("patches/%s is not a regular file" % name)
        n = int(m.group(1))
        if n in found:
            raise refuse("two patches have the number %d: %s and %s" % (n, os.path.basename(found[n]), name))
        found[n] = p
    if not found:
        raise refuse("patches/ has no .patch file")
    gaps = [n for n in range(1, max(found) + 1) if n not in found]
    if gaps or min(found) != 1:
        raise refuse("the patch numbers have a gap: missing %s (found %s)" % (
            ", ".join(str(n) for n in gaps) or "1", ", ".join(str(n) for n in sorted(found))))
    return [(n, found[n]) for n in sorted(found)]


def commit_message(handoff, n):
    p = os.path.join(handoff, "commit-messages", "%d.txt" % n)
    if os.path.islink(p) or not os.path.isfile(p):
        raise refuse("patch %d has no commit-messages/%d.txt" % (n, n))
    with open(p, encoding="utf-8", errors="replace") as f:
        return f.read().strip("\n")


_ESC = {"a": 7, "b": 8, "f": 12, "n": 10, "r": 13, "t": 9, "v": 11, '"': 34, "\\": 92}
HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")


def git_unquote(body):
    """The text inside a C-quoted name git prints for a path with unusual bytes (octal escapes for non-ASCII)."""
    out, i = bytearray(), 0
    while i < len(body):
        c = body[i]
        if c == "\\" and i + 1 < len(body):
            if re.match(r"[0-3][0-7]{2}", body[i + 1:i + 4]):
                out.append(int(body[i + 1:i + 4], 8))
                i += 4
                continue
            if body[i + 1] in _ESC:
                out.append(_ESC[body[i + 1]])
                i += 2
                continue
        out += c.encode("utf-8")
        i += 1
    return out.decode("utf-8", "replace")


def unsafe_name(name):
    """Why a path in a patch header must not be applied, or None."""
    name = name.strip().split("\t")[0]
    name = re.sub(r'"((?:[^"\\]|\\.)*)"', lambda m: git_unquote(m.group(1)), name)  # "a/\303\251.md" is a/\u00e9.md
    if name in ("/dev/null", ""):
        return None
    if name.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", name) or "\\" in name:
        return "an absolute or backslash path"
    if ".." in re.split(r"[/ ]", name) or "//" in name:
        return "a `..` or empty path component"
    return None


def check_patch_paths(n, path):
    """Refuse a patch that could write outside the copy (absolute path, `..`) or create a symlink. Only header lines
    are read: the lines of a hunk are skipped by their counts (a removed line `-- see ../x` is not a file name)."""
    old = new = 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.rstrip("\n")
            if old > 0 or new > 0:
                c = line[:1]
                if c in (" ", ""):
                    old, new = old - 1, new - 1
                    continue
                if c in ("-", "+", "\\"):
                    old, new = old - (c == "-"), new - (c == "+")
                    continue
                old = new = 0  # not a hunk line: the counts were wrong, read it as a header
            h = HUNK.match(line)
            if h:
                old = int(h.group(1)) if h.group(1) is not None else 1
                new = int(h.group(2)) if h.group(2) is not None else 1
                continue
            if BAD_MODE.match(line):
                raise refuse("patch %d creates or changes a symlink (mode 120000): a symlink in the input could lead outside it" % n)
            m = NAME_LINE.match(line)
            if m:
                why = unsafe_name(m.group(1))
                if why:
                    raise refuse("patch %d names %s: %r" % (n, why, line[:120]))


def export_base(repo, sha, dest):
    os.makedirs(dest)
    arch = subprocess.run([gitprep.git_bin(), "-C", repo, "archive", "--format=tar", sha], capture_output=True,
                          env=git_env())
    if arch.returncode != 0:
        raise refuse("git archive %s failed: %s" % (sha[:12], arch.stderr.decode(errors="replace")[-300:]))
    subprocess.run(["tar", "-x", "-C", dest], input=arch.stdout, check=True)


def apply_all(tree, patches):
    for n, p in patches:
        r = subprocess.run([gitprep.git_bin(), "apply", "--whitespace=nowarn", p], cwd=tree, env=git_env(tree),
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise refuse("patch %d (%s) does not apply to the base (after patches 1..%d): %s" % (
                n, os.path.basename(p), n - 1, r.stderr.strip()[-400:]))


def escapes(tree):
    """Paths in the copy whose real location is outside it (a symlink in the way)."""
    root = os.path.realpath(tree)
    bad = []
    for d, dirs, files in os.walk(tree):
        for x in dirs + files:
            p = os.path.join(d, x)
            if os.path.islink(p):
                t = os.path.realpath(p)
                if t != root and not t.startswith(root + os.sep):
                    bad.append(os.path.relpath(p, tree))
    return bad


def tree_files(tree):
    out = {}
    for d, dirs, files in os.walk(tree):
        for x in files + [x for x in dirs if os.path.islink(os.path.join(d, x))]:
            p = os.path.join(d, x)
            out[os.path.relpath(p, tree)] = p
    return out


def worktree_files(wt):
    p = subprocess.run([gitprep.git_bin(), "-C", wt, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                       capture_output=True, env=git_env())
    if p.returncode != 0:
        raise refuse("cannot list the worktree %s: %s" % (wt, p.stderr.decode(errors="replace")[-200:]))
    out = {}
    for rel in p.stdout.decode("utf-8", "surrogateescape").split("\0"):
        f = os.path.join(wt, rel)
        if rel and os.path.lexists(f) and (os.path.islink(f) or not os.path.isdir(f)):  # a deleted file is not there
            out[rel] = f
    return out


def _same(a, b):
    if os.path.islink(a) or os.path.islink(b):
        return os.path.islink(a) and os.path.islink(b) and os.readlink(a) == os.readlink(b)
    if bool(os.stat(a).st_mode & 0o111) != bool(os.stat(b).st_mode & 0o111):
        return False
    with open(a, "rb") as x, open(b, "rb") as y:
        return x.read() == y.read()


def differences(tree, wt):
    """[(path, how)] where the patched copy and the lane's worktree differ."""
    t, w = tree_files(tree), worktree_files(wt)
    diff = [(k, "only in the worktree: the patches do not carry it") for k in w if k not in t]
    diff += [(k, "only after the patches: the worktree does not have it") for k in t if k not in w]
    diff += [(k, "content or mode differs") for k in t if k in w and not _same(t[k], w[k])]
    return sorted(diff)


def make_diff(base_dir, tree, dest, scratch):
    """One diff from the exported base to the patched copy, with a throw-away index (no commit, no identity)."""
    subprocess.run([gitprep.git_bin(), "init", "-q", "--bare", scratch], check=True, env=git_env(), capture_output=True)
    trees = []
    for d in (base_dir, tree):
        env = dict(git_env(), GIT_DIR=scratch, GIT_WORK_TREE=d, GIT_INDEX_FILE=os.path.join(scratch, "idx-%d" % len(trees)))
        for argv in (["add", "-A", "-f", "."], ["write-tree"]):
            p = subprocess.run([gitprep.git_bin()] + argv, cwd=d, env=env, capture_output=True, text=True)
            if p.returncode != 0:
                raise refuse("git %s failed on the copy: %s" % (argv[0], p.stderr.strip()[-300:]))
        trees.append(p.stdout.strip())
    p = subprocess.run([gitprep.git_bin(), "diff", "--binary", trees[0], trees[1]], env=dict(git_env(), GIT_DIR=scratch),
                       capture_output=True)
    if p.returncode != 0:
        raise refuse("git diff failed: %s" % p.stderr.decode(errors="replace")[-300:])
    with open(dest, "wb") as f:
        f.write(p.stdout)
    return len(p.stdout)


def spec_block(r, ln):
    """The lane's block of the round prompt note (its `# ... LANE ...` heading to the next `# ` heading, or to the
    closing ``` of the fence it stands in), placeholders filled; None when the round has no prompt note or no heading names the lane."""
    note = (r.get("prompt") or {}).get("file")
    if not note or not os.path.isfile(note):
        return None
    with open(note, encoding="utf-8") as f:
        lines = f.read().split("\n")
    heads, outer, mode, first = [], {}, None, False  # outer[i]: heading i is the first line of a ```text block
    for i, line in enumerate(lines):
        if re.match(r"^```text\s*$", line) and mode is None:
            mode, first = "text", True  # a block written by `pai round new --prompt`: only its first line is a heading
        elif line.startswith("```"):
            mode = None if mode else "code"  # a code block inside a lane's text: its `# comment` lines are not headings
            first = False
        elif line.startswith("# ") and (mode is None or (mode == "text" and first)):
            heads.append(i)
            outer[i] = mode == "text"
        if line.strip() and not re.match(r"^```text\s*$", line):
            first = False
    others = [re.compile(r"(?<![\w-])%s(?![\w-])" % re.escape(l["name"])) for l in r["lanes"] if l["name"] != ln["name"]]
    pat = re.compile(r"(?<![\w-])%s(?![\w-])" % re.escape(ln["name"]))
    # the lane's own heading: names it, and (before one that names it among others, like a review lane's) names no other lane
    cands = [(any(o.search(lines[i]) for o in others), m.start(), i) for i in heads for m in [pat.search(lines[i])] if m]
    if not cands:
        return None
    start = min(cands)[2]
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if outer[start] and lines[j].startswith("```"):
            end = j
            break
        if not outer[start] and j in outer:
            end = j - 1 if outer[j] and lines[j - 1].startswith("```text") else j
            break
    text = "\n".join(lines[start:end]).rstrip("\n") + "\n"
    return round_prompt.fill(text, round_prompt.lane_values(r, ln), set())


def copy_regular(src, dst):
    """Copy a folder of regular files; a symlink or special file is refused (it could lead out of the folder)."""
    for d, dirs, files in os.walk(src):
        for x in dirs + files:
            p = os.path.join(d, x)
            if os.path.islink(p):
                raise refuse("%s is a symlink" % p)
    for d, dirs, files in os.walk(src):
        os.makedirs(os.path.join(dst, os.path.relpath(d, src)), exist_ok=True)
        for x in files:
            if not stat.S_ISREG(os.lstat(os.path.join(d, x)).st_mode):
                raise refuse("%s is not a regular file" % os.path.join(d, x))
            shutil.copyfile(os.path.join(d, x), os.path.join(dst, os.path.relpath(d, src), x))


def present_left_out(handoff, work_dir):
    names = []
    for base in (handoff, work_dir):
        try:
            names += [os.path.join(os.path.basename(base), n) + ("/" if os.path.isdir(os.path.join(base, n)) else "")
                      for n in sorted(os.listdir(base)) if n not in ("patches", "commit-messages", "proposals", "DONE", "queue.log")]
        except OSError:
            pass
    return names


def lock_down(root, top=True):
    """Files 0444 (0555 when executable), folders 0555; with top=False the root itself stays writable (a folder cannot
    be renamed into another folder while it is read-only: the caller locks it after the rename)."""
    for d, dirs, files in os.walk(root, topdown=False):
        for x in files:
            p = os.path.join(d, x)
            if not os.path.islink(p):
                os.chmod(p, 0o555 if os.stat(p).st_mode & 0o111 else 0o444)
        if top or d != root:
            os.chmod(d, 0o555)


def unlock(root):
    for d, dirs, files in os.walk(root):
        try:
            os.chmod(d, 0o755)
        except OSError:
            pass


def remove(path):
    if os.path.lexists(path):
        unlock(path)
        shutil.rmtree(path, ignore_errors=True)


def review_input(r, lane_name, rev_name, write=False, spec_file=None, log=print):
    """Build (or, without write, only check) the review input. Returns a report dict; raises RoundError(REFUSED...)."""
    if lane_name == rev_name:
        raise refuse("REVLANE is LANE (%s): a lane does not review itself" % lane_name)
    names = [l["name"] for l in r["lanes"]]
    for n, what in ((lane_name, "LANE"), (rev_name, "REVLANE")):
        if n not in names:
            raise refuse("%s %r is not in round %s (lanes: %s)" % (what, n, r["round"], ", ".join(names)))
    ln, rev = rnd.lane(r, lane_name), rnd.lane(r, rev_name)
    handoff, wt = ln["handoff_dir"], ln["worktree"]
    if not os.path.isfile(os.path.join(handoff, "DONE")):
        raise refuse("lane %s has no DONE in %s: it is not finished" % (lane_name, handoff))
    target = os.path.join(rev["work_dir"], "input")
    if os.path.lexists(target):
        raise refuse("%s exists already; it is not replaced (move it away first)" % target)
    patches = numbered_patches(handoff)
    msgs = [(n, commit_message(handoff, n)) for n, _ in patches]
    for n, p in patches:
        check_patch_paths(n, p)
    if not os.path.isdir(wt):
        raise refuse("lane %s has no worktree at %s to compare the result with" % (lane_name, wt))
    spec = None
    if spec_file:
        if not os.path.isfile(spec_file):
            raise refuse("--spec %s is not a file" % spec_file)
        with open(spec_file, encoding="utf-8") as f:
            spec, spec_src = f.read(), "--spec " + os.path.basename(spec_file)
    else:
        spec, spec_src = spec_block(r, ln), "the lane's block of the round prompt note"
        if spec is None:
            raise refuse("cannot find the lane's block in the round prompt note (%s); give --spec FILE" % (
                (r.get("prompt") or {}).get("file") or "the round has none"))
    parent = rev["work_dir"] if os.path.isdir(rev["work_dir"]) else r["work_root"]
    if write:
        os.makedirs(rev["work_dir"], exist_ok=True)
        parent = rev["work_dir"]
    elif not os.path.isdir(parent):
        raise refuse("work folder %s does not exist" % parent)
    stage = tempfile.mkdtemp(prefix=".review-input-", dir=parent)
    final = os.path.join(stage, "out")
    try:
        base_dir, tree = os.path.join(stage, "base"), os.path.join(final, "tree")
        export_base(r["repo"], r["base_sha"], base_dir)
        os.makedirs(final)
        shutil.copytree(base_dir, tree, symlinks=True)
        apply_all(tree, patches)
        bad = escapes(tree)
        if bad:
            raise refuse("the patched copy has symlinks that lead out of it: %s" % ", ".join(bad[:5]))
        diff = differences(tree, wt)
        if diff:
            raise refuse("the patched copy is not the lane's worktree (%d file(s)):\n%s" % (
                len(diff), "\n".join("    %s: %s" % d for d in diff[:40])))
        nbytes = make_diff(base_dir, tree, os.path.join(final, "lane.diff"), os.path.join(stage, "diff-git"))
        left = present_left_out(handoff, ln["work_dir"])
        with open(os.path.join(final, "lane-commits.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join("commit %d (patches/%s)\n\n%s\n" % (n, os.path.basename(dict(patches)[n]), m) for n, m in msgs))
        os.makedirs(os.path.join(final, "patches"))
        for n, p in patches:
            shutil.copyfile(p, os.path.join(final, "patches", os.path.basename(p)))
        pdir = os.path.join(handoff, "proposals")
        has_prop = os.path.isdir(pdir) and not os.path.islink(pdir) and bool(os.listdir(pdir))
        if has_prop:
            copy_regular(pdir, os.path.join(final, "proposals"))
        with open(os.path.join(final, "spec.md"), "w", encoding="utf-8") as f:
            f.write(spec)
        listing = ["tree/", "lane.diff (%d bytes)" % nbytes, "lane-commits.txt (%d)" % len(msgs),
                   "patches/ (%d)" % len(patches)] + (["proposals/"] if has_prop else []) + ["spec.md (%s)" % spec_src]
        with open(os.path.join(final, "INPUT.md"), "w", encoding="utf-8") as f:
            f.write("# Review input for lane %s (round %s)\n\nBase %s, patches 1..%d applied in order.\n\nIn this folder:\n%s\n\n"
                    "Left out on purpose (not the lane's output):\n%s\n" % (
                        lane_name, r["round"], r["base_sha"], len(patches), "\n".join("- " + x for x in listing),
                        "\n".join("- %s: %s" % x for x in LEFT_OUT)))
        report = {"target": target, "contents": listing, "left_out_present": left, "patches": len(patches),
                  "written": False}
        if write:
            lock_down(final, top=False)
            if os.path.lexists(target):
                raise refuse("%s appeared while the input was being built; nothing was replaced" % target)
            os.rename(final, target)
            os.chmod(target, 0o555)
            report["written"] = True
        return report
    finally:
        remove(stage)


def main(a, r, out):
    log = lambda s: print(s, file=out, flush=True)  # noqa: E731
    rep = review_input(r, a.lane, a.revlane, write=a.write, spec_file=rnd.expand(a.spec) if a.spec else None, log=log)
    log("pai round review-input %s -> %s%s" % (a.lane, a.revlane, "" if a.write else "  (preview: nothing was written)"))
    log("  target: %s" % rep["target"])
    for x in rep["contents"]:
        log("  + %s" % x)
    log("  left out on purpose (the reviewer does not see the lane's own account):")
    for name, why in LEFT_OUT:
        log("  - %s: %s" % (name, why))
    if rep["left_out_present"]:
        log("  present and not copied: %s" % ", ".join(rep["left_out_present"]))
    log("  the Git repository was not changed (no branch, commit or worktree edit)")
    log("  written, read-only" if rep["written"] else "  add --write to create it (read-only)")
    return 0
