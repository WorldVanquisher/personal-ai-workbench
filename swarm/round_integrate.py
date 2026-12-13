"""pai round integrate: put every lane's work together on a scratch copy of the base, and say what
breaks, before anything is merged.

    pai round integrate [ROUND.json] --plan [--order L1,L2,...] [--proposals none|all] [--with-reviews] [--test] [--write]

--with-reviews (off by default; without it nothing below changes)
  After each lane's own patch and before the next lane, the proposals/*.patch of its review lane are
  applied. The review lane of X is the lane of the same round named exactly `Xrev`; nothing else is
  guessed. No such lane, no DONE in its handoff folder, or no patch: one plan line each, not an error.
  Each review patch gets its own line (applies or not, files touched, earlier patches that touch the
  same files or conflict). A patch that is empty, binary, a rename or copy, a symbolic link, or has a
  path outside the repository is REFUSED with the reason (counted with the conflicts, exit 1); the rest
  goes on. A REVIEW.md that mentions a blocker gets one line "read it first": nothing is concluded.
  A DONE review lane's patches are not applied a second time by --proposals all.

--plan
  For each lane, in --order (default: ROUND.json's lane order):
    patch       the newest checkpoint folder's cumulative.patch. A checkpoint without one (some
                lanes seal only HANDOFF.md) falls back to the lane's worktree: `git diff BASE` plus
                its untracked files, read-only, labelled `worktree` (not sealed)
    proposals   not applied unless you ask: a proposal is a change nobody has approved. --proposals all
                applies every proposals/*.patch of every lane, lane by lane, after the lanes' patches; the
                output and INTEGRATION.md name each proposal that was applied, or that was left out
  The base is exported (`git archive BASE`, no repository, nothing to commit) into
  <work_root>/integrate/<UTC time>/tree, and each patch is applied there with `git apply`. A patch
  that does not apply cleanly is applied with --reject: what applies stays, each rejected hunk is
  a CONFLICT (kept under .../rejects/), and integration continues so every conflict is seen at once.
  Exception: release/allowlist.txt is a set of lines (build_bundle refuses duplicates and missing
  files). A rejected change to it is merged as a union: each added line that is not there yet and
  names a file present in the merged copy is added; lines naming files that are not in the copy are
  skipped and listed; a change that removes lines stays a CONFLICT. Reported as `ok (line union)`.
  A rejected patch whose result for every rejected file equals the merged copy (a proposal written
  "base -> both lanes' changes") is `ok (already in the merged copy)`, not a conflict.
  Likewise a file the lane declares in LANES.toml scope.append_only: when it is in the base and both
  the copy and this patch only added lines to it, both sides' lines are kept, in --order
  (`ok (append-only union)`; INTEGRATION.md names the file: read it, a union can be wrong code).
  Hot files: every path two or more patches touch, the known hot spots (pai/launch.py, pai/cli.py,
  swarm/workbench.py, release/allowlist.txt, pyproject.toml) first.
  Open dependencies: the Blockers section of each lane's newest HANDOFF.md and the lines of its
  NEXT-PR.md that name a precondition (前提 / 依赖 / depends / requires / after).
Stale data (refused): a lane whose queue (<work_dir>/queue.log) records a checkpoint newer than
  the checkpoint folder the plan used, or a lane of ROUND.json left out of --order. INTEGRATION.md
  then starts with a STALE warning and the exit code is 3 (1 for conflicts or failed tests).
--resolutions FILE (off by default)
  Approved ways to settle a conflict, written by the owner or the mastermind (JSON, format
  pai-resolutions/1): {"resolutions": [{"file": "pai/cli.py", "how": "both", "patch": "prompts-lane",
  "note": "...", "by": "mastermind"}]}. how: both (git merge-file --union of the copy before the
  patch, the base and the patch's own result: both sides' lines kept), ours (keep the copy, drop
  the patch's change to that file), theirs (the patch's own result on the base), or file (the
  resolved content at "path", checked against "sha256" when given). "patch" (optional) limits the
  entry to one patch name. A settled file is `ok (resolved: HOW)` and listed in INTEGRATION.md.
--test
  On the merged copy, the project's approved test check: the `test` entry of the project's
  [review.checks] (what `pai init --check test=COMMAND` sets), with a test-only git identity
  (example.invalid). Without one, a tree with tools/verify.py (PAI's own repository) still runs
  `tools/verify.py` (tests/ and swarm/tests strictly, and the rest this machine can run); otherwise it
  stops and prints the command that sets one. The summary and exit code are kept; verify's full logs
  stay in .../verify/ (another check's output is in test.out).
  The copy is an export of the base, so installed dependencies are not in it. The project setting
  review.integrate_copy_dirs (such as ["node_modules"]) names folders copied from the main clone
  into the copy before the check: a real copy, never a link, and nothing is installed. A folder
  that a link in the main clone leads out of the repository is copied too, with a warning.
--write
  INTEGRATION.md (a managed note, kind integration/1) and INTEGRATION.json in the round's state
  folder: patch sha256s, order, conflicts, hot files, test results, open dependencies, and a merge
  plan DRAFT built from each lane's NEXT-PR.md (lanes in order, their commits and checks), for the
  owner to approve. Nothing is pushed, committed or merged by this command.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import time

import gitprep
import round as rnd
import wbconfig
import round_status as rs

LINE_SETS = ("release/allowlist.txt",)  # files that are a set of lines: a conflict is merged as a union
DEP_MANIFESTS = ("package.json", "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock",
                 "bun.lockb", "requirements.txt", "pyproject.toml", "poetry.lock", "uv.lock", "go.mod", "go.sum", "Cargo.toml",
                 "Cargo.lock", "Gemfile", "Gemfile.lock", "composer.json", "composer.lock")
HOT = ("pai/launch.py", "pai/cli.py", "swarm/workbench.py", "release/allowlist.txt", "pyproject.toml")
DEP_RE = re.compile(r"前提|依赖|等 ?core|等 ?docs|等 ?prompts|depends|requires|\bafter\b|blocked", re.I)
IDENT = {"GIT_AUTHOR_NAME": "PAI Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
         "GIT_COMMITTER_NAME": "PAI Test", "GIT_COMMITTER_EMAIL": "test@example.invalid"}


def checkpoints(handoff_dir):
    """Checkpoint folders, newest first (cp-* and final)."""
    try:
        cps = [e for e in os.scandir(handoff_dir) if e.is_dir() and (e.name.startswith(("cp-", "final-")) or e.name == "final")]
    except OSError:
        return []
    return [e.path for e in sorted(cps, key=lambda e: (e.stat().st_mtime, e.name), reverse=True)]


def worktree_patch(ln, base, dest):
    """`git diff BASE` of the lane's worktree plus its untracked files; read-only."""
    wt = ln["worktree"]
    if not os.path.isdir(wt):
        return None
    parts = []
    p = gitprep.git(wt, "diff", "--binary", base, "--", ".")
    if p.returncode != 0:
        return None
    parts.append(p.stdout)
    others = gitprep.out(wt, "ls-files", "--others", "--exclude-standard", "-z")
    for f in sorted(x for x in (others or "").split("\0") if x):
        if "__pycache__" in f.split("/"):
            continue
        q = gitprep.git(wt, "diff", "--no-index", "--binary", "/dev/null", f)
        parts.append(q.stdout)
    with open(dest, "w", encoding="utf-8") as fh:
        fh.write("".join(parts))
    return dest


def lane_patch(r, ln, scratch):
    """{"lane", "source", "path", "sha256", "checkpoint"} or None when there is nothing to apply."""
    cps = checkpoints(ln.get("handoff_dir") or "")
    newest = cps[0] if cps else None
    ev = last_checkpoint_event(ln)  # the folder the lane's queue last sealed beats the newest by mtime
    hand = (ev or {}).get("handoff") or ""
    if hand and os.path.isabs(hand) and os.path.isfile(os.path.join(os.path.dirname(hand), "cumulative.patch")) and \
            os.path.realpath(os.path.dirname(os.path.dirname(hand))) == os.path.realpath(ln.get("handoff_dir") or ""):
        newest = os.path.dirname(hand)
    if newest and os.path.isfile(os.path.join(newest, "cumulative.patch")):
        path = os.path.join(newest, "cumulative.patch")
        return {"lane": ln["name"], "source": "checkpoint", "checkpoint": os.path.basename(newest), "path": path,
                "sha256": rnd.sha256_file(path)}
    dest = os.path.join(scratch, "patches", "%s-worktree.patch" % ln["name"])
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if worktree_patch(ln, r["base_sha"], dest) and os.path.getsize(dest) > 0:  # an unchanged worktree has nothing to apply
        return {"lane": ln["name"], "source": "worktree (the newest checkpoint %s has no cumulative.patch)" % (
            os.path.basename(newest) if newest else "-"), "checkpoint": os.path.basename(newest) if newest else None,
            "path": dest, "sha256": rnd.sha256_file(dest)}
    return None


def touched(patch_path):
    """Paths a patch touches (git or plain unified diff headers)."""
    out = set()
    try:
        f = open(patch_path, encoding="utf-8", errors="replace")
    except OSError:
        return out
    with f:
        for line in f:
            m = re.match(r"^diff --git a/(\S+) b/(\S+)", line)
            if m:
                out.add(m.group(2) if m.group(2) != "/dev/null" else m.group(1))
                continue
            m = re.match(r"^\+\+\+ (?:b/)?(\S+)", line)
            if m and m.group(1) != "/dev/null":
                out.add(m.group(1))
    return out


def _git_env(tree):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CEILING_DIRECTORIES"] = os.path.dirname(tree)  # never find a repository above the copy
    return env


def patched_base(base_tree, rel, patch_path):
    """What the patch alone makes of the base's `rel` (bytes), or None when it does not apply there."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(base_tree, rel)
        dst = os.path.join(tmp, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.isfile(src):
            shutil.copy(src, dst)
        p = subprocess.run([gitprep.git_bin(), "apply", "--whitespace=nowarn", "--include=" + rel, patch_path], cwd=tmp,
                           env=_git_env(tmp), capture_output=True, text=True)
        if p.returncode != 0 or not os.path.isfile(dst):
            return None
        with open(dst, "rb") as f:
            return f.read()


def same_as_proposed(tree, base_tree, rel, patch_path):
    """True when the merged copy's `rel` is exactly what the patch makes of the base's `rel`
    (a proposal written against the base that the lanes already applied, e.g. "base -> both")."""
    got = patched_base(base_tree, rel, patch_path)
    if got is None or not os.path.isfile(os.path.join(tree, rel)):
        return False
    with open(os.path.join(tree, rel), "rb") as b:
        return got == b.read()


# -- approved resolutions (--resolutions) ----------------------------------------------------------
HOWS = ("both", "ours", "theirs", "file")


def load_resolutions(path):
    """{"path", "sha256", "entries": [...]} from a pai-resolutions/1 JSON file; RoundError when malformed."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise rnd.RoundError("cannot read the resolutions file %s: %s" % (path, e))
    if not isinstance(data, dict) or data.get("format", "pai-resolutions") != "pai-resolutions" or \
            not isinstance(data.get("resolutions"), list):
        raise rnd.RoundError("%s is not a pai-resolutions/1 file ({\"resolutions\": [...]})" % path)
    entries = []
    for i, e in enumerate(data["resolutions"], 1):
        if not isinstance(e, dict) or not e.get("file") or e.get("how") not in HOWS:
            raise rnd.RoundError("%s: resolution %d needs \"file\" and \"how\" (one of %s)" % (path, i, ", ".join(HOWS)))
        if e["how"] == "file":
            src = e.get("path") or ""
            src = src if os.path.isabs(src) else os.path.join(os.path.dirname(os.path.abspath(path)), src)
            if not os.path.isfile(src):
                raise rnd.RoundError("%s: resolution %d (how file) names a missing path %r" % (path, i, e.get("path")))
            if e.get("sha256") and rnd.sha256_file(src) != e["sha256"]:
                raise rnd.RoundError("%s: resolution %d: %s does not match its sha256" % (path, i, src))
            e = dict(e, path=src)
        entries.append(e)
    return {"path": os.path.abspath(path), "sha256": rnd.sha256_file(path), "entries": entries,
            "approved_by": data.get("approved_by")}


def find_resolution(res, rel, patch_name):
    for e in (res or {}).get("entries", []):
        if e["file"] == rel and (not e.get("patch") or e["patch"] == patch_name):
            return e
    return None


def resolve(tree, base_tree, rel, patch_path, before, entry):
    """Settle one conflicting file by an approved entry. Returns None (done) or why it could not."""
    target = os.path.join(tree, rel)
    how = entry["how"]
    if how == "file":
        shutil.copy(entry["path"], target)
        return None
    if how == "ours":
        if before is None:
            if os.path.exists(target):
                os.remove(target)
        else:
            with open(target, "wb") as f:
                f.write(before)
        return None
    theirs = patched_base(base_tree, rel, patch_path)
    if theirs is None:
        return "the patch does not apply to the base's %s on its own" % rel
    if how == "theirs":
        with open(target, "wb") as f:
            f.write(theirs)
        return None
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        paths = []
        for name, data in (("ours", before or b""), ("base", None), ("theirs", theirs)):
            fp = os.path.join(tmp, name)
            if data is None:
                src = os.path.join(base_tree, rel)
                data = b""
                if os.path.isfile(src):
                    with open(src, "rb") as fb:
                        data = fb.read()
            with open(fp, "wb") as f:
                f.write(data)
            paths.append(fp)
        p = subprocess.run([gitprep.git_bin(), "merge-file", "-p", "--union"] + paths, capture_output=True, env=_git_env(tmp))
        if p.returncode < 0 or p.returncode > 127:
            return "git merge-file failed: %s" % p.stderr.decode("utf-8", "replace")[-200:]
        with open(target, "wb") as f:
            f.write(p.stdout)
    return None


def apply_patch(tree, item, rejects_dir, base_tree=None, resolutions=None):
    """Apply one patch to the copy: ok | CONFLICT (with rejected files) | FAILED (nothing applied)."""
    env = _git_env(tree)
    before = {}
    for rel in touched(item["path"]):  # the copy before this patch, for an approved resolution
        fp = os.path.join(tree, rel)
        if os.path.isfile(fp):
            with open(fp, "rb") as f:
                before[rel] = f.read()
    base = [gitprep.git_bin(), "apply", "--whitespace=nowarn"]
    chk = subprocess.run(base + ["--check", item["path"]], cwd=tree, env=env, capture_output=True, text=True)
    if chk.returncode == 0:
        p = subprocess.run(base + [item["path"]], cwd=tree, env=env, capture_output=True, text=True)
        return {"result": "ok" if p.returncode == 0 else "FAILED", "detail": p.stderr.strip()[-500:]}
    p = subprocess.run(base + ["--reject", item["path"]], cwd=tree, env=env, capture_output=True, text=True)
    rej = sorted(glob.glob(os.path.join(glob.escape(tree), "**", "*.rej"), recursive=True))
    kept = []
    for f in rej:
        rel = os.path.relpath(f, tree)
        dest = os.path.join(rejects_dir, "%s__%s" % (item["name"], rel.replace(os.sep, "__")))
        os.makedirs(rejects_dir, exist_ok=True)
        shutil.move(f, dest)
        kept.append(rel[:-4])
    msgs = [l for l in (chk.stderr or "").splitlines() if l.startswith("error:")]
    if base_tree and kept and all(same_as_proposed(tree, base_tree, rel, item["path"]) for rel in kept) and \
            not [m for m in msgs if "already exists" in m]:
        return {"result": "ok (already in the merged copy)", "files": kept,
                "detail": "the patch's result for %s equals the merged copy" % ", ".join(kept)}
    unions = {}
    for rel in list(kept) + [m.split(": ")[1] for m in msgs if "already exists in working directory" in m]:
        if rel in LINE_SETS and rel not in unions:
            unions[rel] = union_merge(tree, rel, item["path"])
    exists = [m.split(": ")[1] for m in msgs if "already exists in working directory" in m]
    union_ok = {k for k, u in unions.items() if not u["removals"]}
    open_files = [f for f in dict.fromkeys(list(kept) + exists) if f not in union_ok]
    resolved = []
    if resolutions and base_tree:
        for rel in list(open_files):
            e = find_resolution(resolutions, rel, item["name"])
            if not e:
                continue
            why = resolve(tree, base_tree, rel, item["path"], before.get(rel), e)
            resolved.append({"file": rel, "how": e["how"], "note": e.get("note"), "by": e.get("by") or resolutions.get("approved_by"),
                             "ok": why is None, "why": why})
            if why is None:
                open_files.remove(rel)
    appended = []
    if base_tree:
        for rel in list(open_files):
            if declared_append_only(item, rel) and append_union(tree, base_tree, rel, item["path"], before.get(rel)):
                appended.append(rel)
                open_files.remove(rel)
    if not open_files and (unions or resolved or appended):
        hows = sorted({x["how"] for x in resolved if x["ok"]})
        return {"result": "ok (resolved: %s)" % ", ".join(hows) if resolved else
                          "ok (append-only union)" if appended else "ok (line union)",
                "files": sorted(set(kept) | set(exists)), "union": unions or None, "resolved": resolved or None,
                "appended": appended or None,
                "detail": "; ".join(["%s: +%d, already there %d, skipped (file not in the copy) %d" % (
                    k, len(u["added"]), len(u["present"]), len(u["missing_file"])) for k, u in unions.items()] +
                    ["%s: approved resolution %s%s" % (x["file"], x["how"], " (%s)" % x["note"] if x.get("note") else "")
                     for x in resolved] +
                    ["%s: append-only (LANES.toml scope.append_only): both sides' added lines kept; read the file" % rel
                     for rel in appended])}
    if p.returncode == 0 and not kept and not exists:
        return {"result": "ok", "files": [], "detail": ""}
    return {"result": "CONFLICT", "files": open_files or kept, "detail": "; ".join(msgs[:6])[-800:],
            "union": unions or None, "resolved": resolved or None}


def declared_append_only(item, rel):
    """True when this lane patch's lane declares REL in LANES.toml scope.append_only (a file, or a folder ending in /)."""
    return any(rel == a or (a.endswith("/") and rel.startswith(a)) for a in item.get("append_only") or [])


def _only_adds(base, new):
    """True when every line of BASE is still in NEW, in order (NEW only adds lines)."""
    rest = iter(new.splitlines())
    return all(any(line == other for other in rest) for line in base.splitlines())


def append_union(tree, base_tree, rel, patch_path, before):
    """B3 F-b3-3: two lanes each added lines at the same place of an append-only file. When the file exists in the base
    and neither side removed or changed a base line, keep both sides' lines (git merge-file --union). True when done."""
    src = os.path.join(base_tree, rel)
    theirs = patched_base(base_tree, rel, patch_path)
    if before is None or theirs is None or not os.path.isfile(src):
        return False
    with open(src, "rb") as f:
        base = f.read()
    if not (_only_adds(base, before) and _only_adds(base, theirs)):
        return False
    return resolve(tree, base_tree, rel, patch_path, before, {"how": "both"}) is None


def patch_lines(patch_path, rel):
    """(added, removed) lines of one file's hunks in a patch."""
    added, removed, on = [], [], False
    with open(patch_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.rstrip("\n")
            if line.startswith("diff --git ") or line.startswith("--- "):
                on = False if line.startswith("diff --git ") else on
                continue
            if line.startswith("+++ "):
                on = line[4:].split("\t")[0] in ("b/" + rel, rel)
                continue
            if on and line.startswith("+"):
                added.append(line[1:])
            elif on and line.startswith("-"):
                removed.append(line[1:])
    return added, removed


def union_merge(tree, rel, patch_path):
    """Merge a rejected change to a line-set file: add each added line that is missing (and whose
    path exists in the merged copy). Returns {"added", "present", "missing_file", "removals"}."""
    path = os.path.join(tree, rel)
    have = []
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            have = f.read().splitlines()
    added, removed = patch_lines(patch_path, rel)
    res = {"added": [], "present": [], "missing_file": [], "removals": [l for l in removed if l not in added]}
    for l in added:
        t = l.strip()
        if not t or t.startswith("#"):
            continue
        if t in have:
            res["present"].append(t)
        elif not os.path.exists(os.path.join(tree, t)):
            res["missing_file"].append(t)
        else:
            have.append(t)
            res["added"].append(t)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(have) + "\n")
    return res


def section(text, title_re):
    m = re.search(r"^##+\s*(?:%s).*?$(.*?)(?=^##\s|\Z)" % title_re, text, re.M | re.S)
    return m.group(1).strip() if m else ""


def dependencies(ln):
    out = []
    cps = checkpoints(ln.get("handoff_dir") or "")
    if not cps:
        return out
    for name, rx in (("HANDOFF.md", r"Blockers"), ("NEXT-PR.md", None)):
        p = os.path.join(cps[0], name)
        if not os.path.isfile(p):
            continue
        with open(p, encoding="utf-8", errors="replace") as f:
            text = f.read()
        lines = section(text, rx).splitlines() if rx else [l for l in text.splitlines() if DEP_RE.search(l)]
        for l in lines:
            l = l.strip(" -*")
            if l and l not in ("无", "无。", "none", "None") and not l.startswith("|---"):
                out.append({"lane": ln["name"], "from": "%s/%s" % (os.path.basename(cps[0]), name), "text": l[:240]})
    return out


def pr_plan(r, order):
    plan = []
    for name in order:
        ln = rnd.lane(r, name)
        cps = checkpoints(ln.get("handoff_dir") or "")
        np = os.path.join(cps[0], "NEXT-PR.md") if cps else None
        if not np or not os.path.isfile(np):
            plan.append({"lane": name, "branch": ln["branch"], "next_pr": None, "commits": [], "checks": []})
            continue
        with open(np, encoding="utf-8", errors="replace") as f:
            text = f.read()
        commits = re.findall(r"^\s*\d+\.\s+`([^`]+)`", text, re.M) or \
            re.findall(r"^\s*(?:[-*]|\d+\.)\s*`?((?:feat|fix|docs|test|chore|refactor)(?:\([^)]*\))?!?:[^`\n]+)", text, re.M)
        checks = [l.strip(" -*") for l in section(text, r"合并前|Before merg|Checks").splitlines() if l.strip(" -*")]
        plan.append({"lane": name, "branch": ln["branch"], "next_pr": np, "next_pr_sha256": rnd.sha256_file(np),
                     "commits": commits[:20], "checks": checks[:8]})
    return plan


def short_work():
    """A short new folder for verify's --work. verify sets TMPDIR=<work>/tmp and tmux puts its socket
    at $TMPDIR/tmux-UID/default; a Unix socket path holds at most 107 bytes, so under
    <work_root>/integrate/<time>-<random>/verify the socket cannot be created and every tmux-based
    test fails with "no window" (R6-RND-090: test_onboarding, test_guide_next, onboarding)."""
    import tempfile
    root = "/tmp" if os.path.isdir("/tmp") and os.access("/tmp", os.W_OK) else None
    return tempfile.mkdtemp(prefix="piv-", dir=root)


def _specials(folder, names):
    """copytree ignore: sockets and FIFOs (tmux.sock) are not files and cannot be copied."""
    import stat
    out = []
    for n in names:
        try:
            m = os.lstat(os.path.join(folder, n)).st_mode
        except OSError:
            continue
        if stat.S_ISSOCK(m) or stat.S_ISFIFO(m):
            out.append(n)
    return out


def test_command(r, tree):
    """(label, argv) of the check `--test` runs on the merged copy (R7-RUL-025, F27).
    The `test` entry of the project's approved [review.checks] (pai init --check test=COMMAND) wins;
    without one, a tree that has tools/verify.py (PAI's own repository) runs that; else a RoundError that
    names the command to set."""
    path = wbconfig.project_path(r["project"])
    try:
        argv = (wbconfig.get(wbconfig.load(path), "review", "checks") or {}).get("test")
    except Exception:  # an unreadable config is the same as no approved check here; the message names the file
        argv = None
    if isinstance(argv, str):
        import shlex
        argv = shlex.split(argv)
    if not argv and os.path.isfile(os.path.join(tree, "tools", "verify.py")):
        return "tools/verify.py", ["python3", "-B", "tools/verify.py"]
    if not argv or not isinstance(argv, list):
        raise rnd.RoundError(
            "--test: project %s has no approved test check (review.checks.test in %s), and the merged copy has no "
            "tools/verify.py (PAI's own repository).\n  Set it, then run again:  pai init --check 'test=COMMAND'   (for example "
            "test=make test)\n  Or run the tests yourself in the merged copy and leave --test out." % (r["project"], path))
    return " ".join(str(x) for x in argv), [str(x) for x in argv]


def copy_dirs_setting(r):
    """(the folders review.integrate_copy_dirs names, the project file). A file that cannot be read names none: test_command
    then decides what that means for the check."""
    path = wbconfig.project_path(r["project"])
    try:
        dirs = wbconfig.get(wbconfig.load(path), "review", "integrate_copy_dirs")
    except Exception:  # noqa: BLE001  the same rule as test_command
        dirs = None
    return list(dirs or []), path


def _copy_entry(raw, path):
    parts = [x for x in str(raw).split("/") if x not in ("", ".")]
    if not parts or str(raw).startswith(("/", "~")) or "\\" in str(raw) or ".." in parts or ".git" in parts:
        raise rnd.RoundError("--test: review.integrate_copy_dirs in %s: %r is not a folder inside the repository (give a "
                             "relative path such as node_modules or web/node_modules; no '..', no .git)" % (path, raw))
    return "/".join(parts)


def _under(path, parent):
    return gitprep.under(os.path.realpath(path), os.path.realpath(parent))


def copy_dependencies(r, tree, out_dir, items, log):
    """a12 F10: the merged copy is an export of the base, so installed dependencies are not in it. Copy each folder the
    project's review.integrate_copy_dirs names from the main clone into the copy. A real copy, never a link to the folder:
    a check that writes there must not change the clone. Nothing is installed and nothing is fetched. Returns
    (copied, warnings)."""
    dirs, path = copy_dirs_setting(r)
    wanted = [_copy_entry(x, path) for x in dirs]
    copied, warnings = [], []
    for rel in dict.fromkeys(wanted):
        src, dst = os.path.join(r["repo"], rel), os.path.join(tree, rel)
        walk = tree
        for part in rel.split("/"):
            walk = os.path.join(walk, part)
            if os.path.islink(walk):
                raise rnd.RoundError("--test: cannot copy %s: %s in the merged copy is a link (a patch or the base made it), so the "
                                     "check would use whatever it points at" % (rel, os.path.relpath(walk, tree)))
        skip = None
        if os.path.lexists(dst):
            skip = "skipped: already in the merged copy"
        elif not os.path.isdir(src):
            have = [ln["name"] for ln in r["lanes"] if os.path.isdir(os.path.join(ln.get("worktree") or "", rel))]
            raise rnd.RoundError("--test: %s (review.integrate_copy_dirs) is not a folder in the main clone %s; install "
                                 "the dependencies there, then run again%s" % (
                                     rel, r["repo"], " (it exists in the worktree of: %s)" % ", ".join(have) if have else ""))
        elif not os.path.isdir(os.path.dirname(dst)):
            skip = "skipped: its parent folder is not in the merged copy"
        if skip:
            copied.append({"dir": rel, "result": skip, "files": 0, "bytes": 0, "links_outside": []})
        else:
            if _under(out_dir, src):
                raise rnd.RoundError("--test: cannot copy %s: the integration folder %s is inside it" % (rel, out_dir))
            try:
                shutil.copytree(src, dst, symlinks=True, ignore=_specials)
            except (OSError, shutil.Error) as e:
                raise rnd.RoundError("--test: could not copy %s from the main clone: %s" % (rel, str(e)[:300]))
            files, size, outside = 0, 0, []
            for folder, subdirs, names in os.walk(dst):
                for n in subdirs + names:
                    p = os.path.join(folder, n)
                    if os.path.islink(p):
                        if not _under(p, tree):
                            outside.append(os.path.relpath(p, tree))
                    elif n in names:
                        files += 1
                        size += os.path.getsize(p)
            copied.append({"dir": rel, "result": "copied", "files": files, "bytes": size, "links_outside": sorted(outside)})
            if not _under(src, r["repo"]):  # the folder or a level above it is a link in the main clone: copy, but say so
                warnings.append("%s in the main clone resolves to a folder outside the repository (it is, or goes through, a "
                                "link); the contents of that folder were copied: %s" % (rel, os.path.realpath(src)))
            if outside:
                warnings.append("%d link(s) in the copied %s point outside the merged copy, so the check reads (and could "
                                "write) the original there, not the merged code: %s%s" % (
                                    len(outside), rel, ", ".join(sorted(outside)[:5]), " ..." if len(outside) > 5 else ""))
        c = copied[-1]
        log("  deps      %-30s %s%s" % (rel, c["result"], " from the main clone (%d files, %d bytes)" % (c["files"], c["bytes"])
                                       if c["result"] == "copied" else ""))
    if any(c["result"] == "copied" for c in copied):
        changed = sorted({p for it in items for p in it.get("paths") or [] if os.path.basename(p) in DEP_MANIFESTS})
        if changed:
            warnings.append("the patches change %s, but the copied dependencies are the ones installed in the main clone: "
                            "a new or changed dependency is not in them" % ", ".join(changed))
    for w in warnings:
        log("  WARNING   %s" % w)
    return copied, warnings


def copy_hint(r, tree, log):
    """After a failed check with nothing declared: say so when the main clone has node_modules and the merged copy has none."""
    dirs, path = copy_dirs_setting(r)
    if not dirs and os.path.isdir(os.path.join(r["repo"], "node_modules")) and \
            not os.path.lexists(os.path.join(tree, "node_modules")):
        log("  note      the main clone has node_modules and the merged copy does not; if the check failed for that, set "
            "review.integrate_copy_dirs = [\"node_modules\"] in %s (pai config edit)" % path)


def run_check(tree, out_dir, label, argv, timeout=3600):
    """A project's own approved test command on the merged copy: exit code, seconds, output tail."""
    env = dict(_git_env(tree), **IDENT)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    t0 = time.time()
    try:
        p = subprocess.run(argv, cwd=tree, env=env, capture_output=True, text=True, timeout=timeout)
        code, text = p.returncode, p.stdout + p.stderr
    except subprocess.TimeoutExpired:
        code, text = None, "timed out after %ds" % timeout
    except OSError as e:
        code, text = 127, "cannot run %s: %s" % (label, e)
    with open(os.path.join(out_dir, "test.out"), "w", encoding="utf-8") as f:
        f.write(text)
    return {"command": label, "exit": code, "seconds": round(time.time() - t0),
            "steps": {label: {"status": "PASS" if code == 0 else "FAIL", "seconds": round(time.time() - t0), "summary": None}},
            "summary": text.splitlines()[-25:]}


def run_tests(tree, out_dir, timeout=3600):
    env = dict(_git_env(tree), **IDENT)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    final = os.path.join(out_dir, "verify")
    short = short_work()
    work = os.path.join(short, "v")
    t0 = time.time()
    code, text, note = None, "", ""
    try:
        p = subprocess.run(["python3", "-B", "tools/verify.py", "--work", work], cwd=tree, env=env, capture_output=True,
                           text=True, timeout=timeout)
        code, text = p.returncode, p.stdout + p.stderr
    except subprocess.TimeoutExpired:
        code, text = None, "timed out after %ds" % timeout
    finally:  # keep the logs beside the report; the short folder goes
        if os.path.isdir(work):
            try:
                shutil.copytree(work, final, symlinks=True, ignore=_specials, dirs_exist_ok=True)
            except (OSError, shutil.Error) as e:  # the report must not be lost to a log that cannot be copied
                note = "(some verify files were not copied back: %s)\n" % str(e)[:300]
        shutil.rmtree(short, ignore_errors=True)
    text = note + text.replace(work, final)
    work = final
    with open(os.path.join(out_dir, "verify.out"), "w", encoding="utf-8") as f:
        f.write(text)
    steps = {}
    try:
        with open(os.path.join(work, "verify-report.json"), encoding="utf-8") as f:
            rep = json.load(f)
        for s in rep.get("steps") or []:  # verify-report.json: [{"step", "result", "detail", "seconds", "ci"}]
            name = isinstance(s, dict) and (s.get("step") or s.get("name"))
            if name:
                summ = s.get("detail") or s.get("summary") or s.get("reason")
                steps[name] = {"status": s.get("result") or s.get("status"), "seconds": s.get("seconds"),
                               "summary": summ.replace(os.path.join(short, "v"), final) if isinstance(summ, str) else summ}
    except (OSError, ValueError):
        pass
    tail = [l for l in text.splitlines() if re.search(r"\b(PASS|FAIL|SKIPPED|passed|failed|skipped)\b", l)][-25:]
    return {"command": "tools/verify.py", "exit": code, "seconds": round(time.time() - t0), "steps": steps, "summary": tail}


def last_checkpoint_event(ln):
    """The newest checkpoint event in the lane's queue log (<work_dir>/queue.log), or None."""
    last = None
    try:
        with open(os.path.join(ln.get("work_dir") or "", "queue.log"), encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("event") == "checkpoint":
                    last = e
    except OSError:
        return None
    return last


def _utc(ts):
    import calendar
    try:
        return calendar.timegm(time.strptime(ts, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return None


STALE_GRACE = 600  # seconds a checkpoint event may follow its own folder (seal, then HANDOFF, then the event)


def stale_reasons(r, order, items):
    """Why this plan works on stale data: a lane's queue has a checkpoint newer than the folder the
    plan used, or a lane of ROUND.json is not in the plan."""
    out = []
    left = [l["name"] for l in r["lanes"] if l["name"] not in order]
    if left:
        out.append("lane(s) in ROUND.json not in the plan: %s" % ", ".join(left))
    used = {it["lane"]: it for it in items if it.get("kind") == "lane"}
    for n in order:
        ln = rnd.lane(r, n)
        ev = last_checkpoint_event(ln)
        if not ev:
            continue
        it = used.get(n)
        cp_name = it.get("checkpoint") if it else None
        cp_path = os.path.join(ln.get("handoff_dir") or "", cp_name) if cp_name else None
        hand = ev.get("handoff")
        if hand and os.path.isabs(hand):
            folder = os.path.dirname(hand)
            if not cp_path or os.path.realpath(folder) != os.path.realpath(cp_path):
                out.append("%s: queue checkpoint %s (%s) is %s, the plan used %s" % (
                    n, ev.get("id"), ev.get("at"), os.path.basename(folder), cp_name or "no checkpoint"))
            continue
        t = _utc(ev.get("at"))
        if t and (not cp_path or not os.path.isdir(cp_path) or t > os.stat(cp_path).st_mtime + STALE_GRACE):
            out.append("%s: queue checkpoint %s at %s is newer than %s" % (n, ev.get("id"), ev.get("at"), cp_name or "any checkpoint folder"))
    return out


def proposal_patches(r, order):
    """Every lane's proposals/*.patch, lane by lane, as integration items."""
    out = []
    for n in order:
        pdir = os.path.join(rnd.lane(r, n).get("handoff_dir") or "", "proposals")
        for p in sorted(glob.glob(os.path.join(glob.escape(pdir), "*.patch"))):
            try:
                digest = rnd.sha256_file(p)
            except OSError:  # a folder, a dangling link, a file nobody can read: listed, not a crash
                digest = "-" * 64
            out.append({"lane": n, "kind": "proposal", "name": "%s-%s" % (n, os.path.basename(p)[:-6]),
                        "source": "proposals/" + os.path.basename(p), "path": p, "sha256": digest})
    return out


REVIEW_SUFFIX = "rev"  # the reviewer of lane X is the lane named exactly X + "rev", in the same round
BLOCKER_RE = re.compile(r"blocker|阻塞", re.I)
# "0 blockers", "no blocker", "没有 blocker": the word is there but the review says there are none
BLOCKER_NONE_RE = re.compile(r"(?:\b0|零|没有|无|\bno|\bnone)\s*(?:条|个|处)?\s*\W{0,2}\s*(?:blockers?|阻塞)", re.I)
# "blocker: 0", "阻塞 无": the count after the word; not when a count stands before it ("1 blocker, 0 major": the 0 is major's)
BLOCKER_NONE_AFTER_RE = re.compile(r"(?:blockers?|阻塞)\W{0,8}(?:\b0\b|零|无|none\b)", re.I)
COUNT_BEFORE_RE = re.compile(r"\d\s*(?:条|个|处)?\s*$")


def _says_none(line):
    if BLOCKER_NONE_RE.search(line):
        return True
    return any(not COUNT_BEFORE_RE.search(line[:m.start()]) for m in BLOCKER_NONE_AFTER_RE.finditer(line))


def mentions_blocker(text):
    """A line of the review that names a blocker and does not say there are none. When in doubt: yes (it is only a reminder)."""
    return any(BLOCKER_RE.search(l) and not _says_none(l) for l in text.splitlines())


def natural_key(path):
    """1.patch, 2.patch, 10.patch in that order (a plain sort puts 10 before 2)."""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", os.path.basename(path))]


def reviewer_of(r, name):
    """The round's lane named `<name>rev`, or None. Nothing else counts: no guessing from a similar name."""
    want = name + REVIEW_SUFFIX
    for ln in r["lanes"]:
        if ln["name"] == want:
            return ln
    return None


def review_patch_problem(path):
    """Why a review patch is refused (a sentence), or None. Looks only at the text: nothing is applied here."""
    if not os.path.isfile(path):
        return "not a readable file (a folder, or a link to nothing)"
    try:
        size = os.path.getsize(path)
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError as e:
        return "cannot be read (%s)" % e.strerror
    if size == 0 or not text.strip():
        return "empty"
    if not re.search(r"^(diff --git |--- )", text, re.M):
        return "no file change in it (not a unified diff)"
    if re.search(r"^(GIT binary patch|Binary files )", text, re.M):
        return "binary change (not applied: read it and apply it by hand)"
    m = re.search(r"^(rename from|rename to|copy from|copy to|similarity index) ", text, re.M)
    if m:
        return "rename or copy (%s): not applied, a rename cannot be told from a delete plus an add here" % m.group(1)
    if re.search(r"^(new|old) file mode 120000", text, re.M) or re.search(r"^index \S+ 120000", text, re.M):
        return "symbolic link in the patch"
    old = new = 0  # lines still to come in the current hunk: a removed "-- ../x" line is content, not a file header
    for line in text.splitlines():
        if line.startswith("diff --git "):
            old = new = 0
        elif old > 0 or new > 0:
            c = line[:1]
            if c == "+":
                new -= 1
            elif c == "-":
                old -= 1
            elif c != "\\":
                old -= 1
                new -= 1
            continue
        h = re.match(r"^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@", line)
        if h:
            old = 1 if h.group(1) is None else int(h.group(1))
            new = 1 if h.group(2) is None else int(h.group(2))
            continue
        m = re.match(r"^(?:diff --git (\S+) (\S+)|--- (\S+)|\+\+\+ (\S+))", line)
        if not m:
            continue
        for raw in m.groups():
            if not raw or raw == "/dev/null":
                continue
            rel = raw.strip('"')
            if rel[:2] in ("a/", "b/"):
                rel = rel[2:]
            norm = os.path.normpath(rel).replace(os.sep, "/")
            if rel.startswith("/") or norm == ".." or norm.startswith("../") or "/.git/" in "/" + norm + "/":
                return "path outside the repository (%s)" % raw[:120]
    return None


def review_items(r, name, log):
    """(items, entry): the reviewer's proposals/*.patch for lane `name` as integration items, and the plan line for it."""
    entry = {"lane": name, "reviewer": None, "state": None, "patches": [], "review_md": None}
    rv = reviewer_of(r, name)
    if not rv:
        entry["state"] = "no review lane (%srev is not in this round)" % name
        log("  review    %-10s %s" % (name, entry["state"]))
        return [], entry
    hd = rv.get("handoff_dir") or ""
    entry["reviewer"] = rv["name"]
    if not hd:  # never look in the current folder instead
        entry["state"] = "%s has no handoff folder in ROUND.json, nothing applied" % rv["name"]
        log("  review    %-10s %s" % (name, entry["state"]))
        return [], entry
    for cand in [hd] + checkpoints(hd)[:1]:
        md = os.path.join(cand, "REVIEW.md")
        if os.path.isfile(md):
            try:
                with open(md, encoding="utf-8", errors="replace") as f:
                    has = mentions_blocker(f.read())
            except OSError:
                has = False
            entry["review_md"] = {"path": md, "mentions_blocker": has}
            break
    if not os.path.isfile(os.path.join(hd, "DONE")):
        entry["state"] = "%s has no DONE: its review is not final, nothing applied" % rv["name"]
        log("  review    %-10s %s" % (name, entry["state"]))
        return [], entry
    found = sorted(glob.glob(os.path.join(glob.escape(hd), "proposals", "*.patch")), key=natural_key)
    if not found:
        entry["state"] = "%s is DONE and has no proposals/*.patch" % rv["name"]
    else:
        entry["state"] = "%s is DONE: %d review patch(es) after %s's own" % (rv["name"], len(found), name)
    log("  review    %-10s %s" % (name, entry["state"]))
    items = []
    for p in found:
        it = {"lane": rv["name"], "reviews": name, "kind": "review", "name": "%s-review-%s" % (name, os.path.basename(p)[:-6]),
              "source": "%s/proposals/%s" % (rv["name"], os.path.basename(p)), "path": p, "sha256": "-" * 64}
        why = review_patch_problem(p)
        if why is None:
            try:
                it["sha256"] = rnd.sha256_file(p)
            except OSError as e:  # unreadable after all: refused, never a crash
                why = "cannot be read (%s)" % e.strerror
        if why:
            it["refused"] = why
        items.append(it)
        entry["patches"].append(it["name"])
    if entry["review_md"] and entry["review_md"]["mentions_blocker"]:
        log("  review    %-10s REVIEW.md mentions a blocker: read it first (%s); this command does not judge it" % (
            name, entry["review_md"]["path"]))
    return items, entry


def integrate(r, order=None, proposals="none", test=False, log=print, resolutions=None, with_reviews=False):
    names = [l["name"] for l in r["lanes"]]
    order = order or names
    for n in order:
        rnd.lane(r, n)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    import tempfile
    os.makedirs(os.path.join(r["work_root"], "integrate"), exist_ok=True)
    out_dir = tempfile.mkdtemp(prefix=stamp + "-", dir=os.path.join(r["work_root"], "integrate"))  # two runs never share one
    tree = os.path.join(out_dir, "tree")
    os.makedirs(tree)
    arch = subprocess.run([gitprep.git_bin(), "-C", r["repo"], "archive", "--format=tar", r["base_sha"]], capture_output=True)
    if arch.returncode != 0:
        raise rnd.RoundError("git archive %s failed: %s" % (r["base_sha"][:12], arch.stderr.decode()[-300:]))
    subprocess.run(["tar", "-x", "-C", tree], input=arch.stdout, check=True)
    base_tree = os.path.join(out_dir, "base")  # pristine, to tell "already applied" from a real conflict
    os.makedirs(base_tree)
    subprocess.run(["tar", "-x", "-C", base_tree], input=arch.stdout, check=True)
    log("pai round integrate %s: base %s exported to %s" % (r["round"], r["base_sha"][:12], tree))
    items = []
    reviews = []
    for n in order:
        it = lane_patch(r, rnd.lane(r, n), out_dir)
        if it:
            items.append(dict(it, kind="lane", name="%s-lane" % n))
        else:
            log("  %-10s nothing to apply (no checkpoint patch, no worktree changes)" % n)
        # right after the lane's own patch, before the next lane; a lane that `review = true` made has no review lane itself
        if with_reviews and not (rnd.lane(r, n).get("def") or {}).get("review_of"):
            got, entry = review_items(r, n, log)
            items += got
            reviews.append(entry)
    found = proposal_patches(r, order)
    if with_reviews:  # a DONE reviewer's patches are handled above, once: never also as proposals
        taken = {e["reviewer"] for e in reviews if e["patches"]}
        found = [x for x in found if x["lane"] not in taken]
    names_of = ["%s/%s" % (it["lane"], it["source"]) for it in found]
    not_applied = [] if proposals == "all" else names_of
    if proposals == "all":
        items += found
        if found:
            log("  proposals: applied %d (this command does not approve them): %s" % (len(found), ", ".join(names_of)))
        else:
            log("  proposals: none found")
    elif found:
        log("  proposals: none applied; %d not applied: %s  (--proposals all applies them to the copy)"
            % (len(found), ", ".join(names_of)))
    seen = {}
    for it in items:
        if it.get("refused"):  # a bad review patch: said so, not applied, and the command goes on
            it.update(result="REFUSED", files=[], detail="not applied: " + it["refused"], paths=[])
            log("  %-9s %-40s %s  (%s)" % (it["result"], it["name"], it["sha256"][:12], it["refused"]))
            continue
        it["paths"] = sorted(touched(it["path"]))
        earlier = {pth: list(seen.get(pth, [])) for pth in it["paths"]}
        for pth in it["paths"]:
            seen.setdefault(pth, []).append(it["name"])
        if it.get("kind") == "lane":  # never a proposal: only what the lane's definition allows it to append to
            it["append_only"] = ((rnd.lane(r, it["lane"]).get("def") or {}).get("scope") or {}).get("append_only") or []
        res = apply_patch(tree, it, os.path.join(out_dir, "rejects"), base_tree, resolutions)
        it.update(res)
        if it.get("kind") == "review":
            bad = not it["result"].startswith("ok")
            it["overlaps"] = sorted({x for v in earlier.values() for x in v})
            it["conflicts_with"] = sorted({x for f in (res.get("files") or []) for x in earlier.get(f, [])}) if bad else []
            log("            review patch touches %s%s%s" % (
                ", ".join(it["paths"]) or "-", "; also touched by %s" % ", ".join(it["overlaps"]) if it["overlaps"] else "",
                "; CONFLICTS with %s" % (", ".join(it["conflicts_with"]) or "the copy as it is") if bad else ""))
        log("  %-9s %-40s %s%s" % (it["result"], it["name"], it["sha256"][:12],
                                   "  (%s)" % ", ".join(res.get("files") or []) if res.get("files") else ""))
    hot = sorted(((p, ns) for p, ns in seen.items() if len(ns) > 1 or p in HOT), key=lambda x: (x[0] not in HOT, x[0]))
    deps = [d for n in order for d in dependencies(rnd.lane(r, n))]
    report = {"format": "pai-integration", "version": 1, "round": r["round"], "base_sha": r["base_sha"], "at": rnd.now(),
              "order": order, "proposals": proposals, "proposals_not_applied": not_applied, "tree": tree,
              "patches": [{k: it.get(k) for k in ("name", "lane", "kind", "source", "checkpoint", "sha256", "result", "files", "union",
                                                  "resolved", "appended", "detail", "paths") + (
                  ("reviews", "overlaps", "conflicts_with") if it.get("kind") == "review" else ())} for it in items],
              "stale": stale_reasons(r, order, items),
              "resolutions": {k: resolutions[k] for k in ("path", "sha256", "approved_by")} if resolutions else None,
              "resolved": [dict(x, patch=it["name"]) for it in items for x in (it.get("resolved") or [])],
              "conflicts": [{"patch": it["name"], "files": it.get("files") or [], "detail": it.get("detail")}
                            for it in items if not it["result"].startswith("ok")],
              "unions": [{"patch": it["name"], "detail": it.get("detail"), "union": it.get("union")}
                         for it in items if it["result"] == "ok (line union)"],
              "appended": [{"patch": it["name"], "files": it["appended"]} for it in items if it.get("appended")],
              "contained": [{"patch": it["name"], "files": it.get("files")} for it in items
                            if it["result"] == "ok (already in the merged copy)"],
              "hot_files": [{"path": p, "patches": ns} for p, ns in hot], "dependencies": deps, "pr_plan": pr_plan(r, order),
              "test": None}
    if with_reviews:
        report["with_reviews"] = reviews
    for why in report["stale"]:
        log("  STALE     %s" % why)
    leftover = [p for p in glob.glob(os.path.join(glob.escape(tree), "**", "__pycache__"), recursive=True)]
    if test:
        check = test_command(r, tree)  # after the patches: tools/verify.py may come from one of them
        copied, warnings = copy_dependencies(r, tree, out_dir, items, log)
        log("  running %s on the merged copy (this takes a while)" % check[0])
        report["test"] = run_tests(tree, out_dir) if check[0] == "tools/verify.py" else run_check(tree, out_dir, *check)
        log("  %s exit %s in %ss%s" % (check[0], report["test"]["exit"], report["test"]["seconds"], "  (WARNING: %d conflict(s) were "
            "applied partially; failures may come from that)" % len(report["conflicts"]) if report["conflicts"] else ""))
        report["test"].update(copied=copied, warnings=warnings)
        if report["test"]["exit"] != 0:
            copy_hint(r, tree, log)
    report["pycache_before_tests"] = len(leftover)
    with open(os.path.join(out_dir, "INTEGRATION.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1, ensure_ascii=False)
    return report


def render(r, rep):
    """The INTEGRATION.md body (between managed markers)."""
    import round_vault as rv
    c = rv.cell
    L = ["", rv.BEGIN, "# %s 集成预演（%s）" % (r["round"], rep["at"]), "",
         "PAI 生成（`pai round integrate`）。在 base `%s` 的导出副本上按顺序打补丁，只是预演：没有 commit，没有 push，没有合并。" % rep["base_sha"][:12],
         "副本：`%s`" % rep["tree"], ""]
    if rep.get("stale"):
        L += ["> [!warning] STALE：这次集成用的是过期数据，结果不能作为合并依据。修正后重跑（每条线交 final 之后，覆盖所有线）。"]
        L += [">", *["> - %s" % c(x) for x in rep["stale"]], ""]
    L += ["## 补丁（按打的顺序）", "", "| # | 补丁 | 来源 | sha256 | 结果 |", "|---|---|---|---|---|"]
    for i, p in enumerate(rep["patches"], 1):
        L.append("| %d | %s | %s | `%s` | %s |" % (i, c(p["name"]), c(p["source"]), p["sha256"], c(p["result"] + (
            "：" + "、".join(p.get("files") or []) if p.get("files") else ""))))
    if "with_reviews" in rep:
        L += ["", "## 复核线的补丁（--with-reviews：复核线 = 名字是 `<线名>rev` 的同轮线；打在该线自己的补丁之后）", ""]
        for e in rep["with_reviews"]:
            L.append("- **%s**：%s" % (e["lane"], c(e["state"])))
            md = e.get("review_md")
            if md and md.get("mentions_blocker"):
                L.append("  - 先读 REVIEW.md（里面提到了 blocker；这条命令不替人判断能不能合）：`%s`" % c(md["path"]))
            for p in rep["patches"]:
                if p.get("kind") == "review" and p.get("reviews") == e["lane"] and p["result"] == "REFUSED":
                    L.append("  - `%s`：REFUSED，没有打；拒绝原因：%s" % (c(p["name"]), c(p.get("detail") or "")))
                elif p.get("kind") == "review" and p.get("reviews") == e["lane"]:
                    L.append("  - `%s`：%s；碰到：%s；%s" % (c(p["name"]), c(p["result"]), c("、".join(p.get("paths") or []) or "（无）"),
                             "和 %s 冲突" % c("、".join(p["conflicts_with"]) or "合并副本现有内容") if p.get("conflicts_with") is not None
                             and not p["result"].startswith("ok") else "同一文件也被 %s 改过" % c("、".join(p["overlaps"]))
                             if p.get("overlaps") else "没有别的补丁碰这些文件"))
    L += ["", "## 冲突（%d）" % len(rep["conflicts"]), ""]
    L += ["- **%s**：%s%s" % (x["patch"], "、".join(x["files"]) or "（整份没打上）", "；" + c(x["detail"]) if x.get("detail") else "")
          for x in rep["conflicts"]] or ["（没有）"]
    L += ["", "## 自动合并（行集合文件，取并集）", ""]
    L += ["- **%s**：%s%s" % (x["patch"], c(x["detail"]), "；跳过：" + "、".join(
        v for u in (x["union"] or {}).values() for v in u["missing_file"]) if any(
        u["missing_file"] for u in (x["union"] or {}).values()) else "") for x in rep.get("unions", [])] or ["（没有）"]
    if rep.get("appended"):
        L += ["", "## 追加合并（LANES.toml 声明的 append_only 文件：两边加的行都保留，请打开看一眼）", ""]
        L += ["- **%s**：%s" % (x["patch"], c("、".join(x["files"]))) for x in rep["appended"]]
    if rep.get("resolutions"):
        rz = rep["resolutions"]
        L += ["", "## 按已审定的解决方式处理", "",
              "清单：`%s`（sha256 `%s`%s）。" % (rz["path"], rz["sha256"][:12], "，审定：%s" % rz["approved_by"] if rz.get("approved_by") else "")]
        L += ["- **%s** `%s`：%s%s%s" % (x["patch"], x["file"], x["how"], "（%s）" % c(x["note"]) if x.get("note") else "",
                                        "" if x["ok"] else "，**没处理成**：%s" % c(x["why"])) for x in rep.get("resolved") or []] \
            or ["（清单里的文件这次都没有冲突）"]
    L += ["", "## 已经包含（补丁的结果和合并后的副本一致）", ""]
    L += ["- **%s**：%s" % (x["patch"], "、".join(x["files"] or [])) for x in rep.get("contained", [])] or ["（没有）"]
    L += ["", "## 热点文件", "", "| 文件 | 改它的补丁 |", "|---|---|"]
    L += ["| %s%s | %s |" % (c(h["path"]), "（热点）" if h["path"] in HOT else "", c("、".join(h["patches"]))) for h in rep["hot_files"]] \
        or ["| （没有） | |"]
    t = rep.get("test")
    L += ["", "## 测试（合并后的副本）", ""]
    if t:
        L += ["`%s` 退出码 **%s**，%s 秒。" % (t.get("command") or "tools/verify.py", t["exit"], t["seconds"])]
        if rep["conflicts"]:
            L += ["", "> [!warning] 副本里还有 %d 个冲突：有冲突的补丁只打上了一部分（--reject），测试失败可能只是部分打上造成的，"
                  "不代表合并后的真实结果。先解决冲突，或者换一个不含冲突补丁的 --order 再测。" % len(rep["conflicts"])]
        if t.get("copied"):
            L += ["", "依赖目录（`review.integrate_copy_dirs`，从主 clone 复制进合并副本）："]
            L += ["- `%s`：%s%s" % (c(x["dir"]), c(x["result"]), "（%d 个文件，%d 字节）" % (x["files"], x["bytes"])
                                   if x["result"] == "copied" else "") for x in t["copied"]]
        for w in t.get("warnings") or []:
            L += ["", "> [!warning] %s" % c(w)]
        L += ["", "| 步骤 | 结果 | 说明 |", "|---|---|---|"]
        L += ["| %s | %s | %s |" % (c(k), c(v.get("status")), c(v.get("summary") or v.get("reason") or "")) for k, v in t["steps"].items()] \
            or ["| （没有步骤报告） | | |"]
        if t["summary"]:
            L += ["", "```"] + t["summary"][-12:] + ["```"]
    else:
        L.append("没跑（加 `--test`）。")
    L += ["", "## 还没解决的依赖", ""]
    L += ["- %s（%s）：%s" % (d["lane"], d["from"], c(d["text"])) for d in rep["dependencies"]] or ["（没有）"]
    applied = [x for x in rep["patches"] if x.get("kind") == "proposal"]
    L += ["", "## 提议补丁", ""]
    L += ["- 打进了合并副本（打进副本不等于批准）：`%s/proposals/%s`" % (x["lane"], x["name"][len(x["lane"]) + 1:] + ".patch")
          for x in applied]
    L += ["- 没有打：`%s`" % x for x in rep.get("proposals_not_applied") or []]
    if not applied and not rep.get("proposals_not_applied"):
        L.append("（没有）")
    L += ["", "## 合并计划（草稿，等 owner 批准；PAI 不会 push）", ""]
    for i, p in enumerate(rep["pr_plan"], 1):
        L.append("%d. **%s**：分支 `%s`，%s" % (i, p["lane"], p["branch"], "NEXT-PR sha `%s`" % p["next_pr_sha256"][:12]
                                                if p.get("next_pr_sha256") else "没有 NEXT-PR.md"))
        L += ["   - commit：`%s`" % x for x in p["commits"]]
        L += ["   - 合并前：%s" % x for x in p["checks"][:4]]
    L += ["", "批准后的执行方式：每条 lane 用 `pai round prplan LANE --commit N --out PLAN.json` 预览，再由 owner 运行 "
          "`pai worktree publish PLAN.json --expect-plan SHA --yes --draft`。", rv.END, ""]
    return "\n".join(L)


def write(r, rep, log=print):
    import round_vault as rv
    rnd.write_atomic(os.path.join(r["state_dir"], "INTEGRATION.json"), json.dumps(rep, indent=1, ensure_ascii=False) + "\n")
    fm = {"round": r["round"], "base": r["base_sha"], "order": rep["order"], "patches": len(rep["patches"]),
          "conflicts": len(rep["conflicts"]), "hot_files": len(rep["hot_files"]),
          "test_exit": (rep.get("test") or {}).get("exit"), "integrated_at": rep["at"]}
    # stale / resolved stay out of the front matter: core's schema (integration kind) does not list them;
    # they are in the body (STALE warning at the top, the resolutions section) and in INTEGRATION.json
    return rv.write_note(os.path.join(r["state_dir"], "INTEGRATION.md"), "integration/1", fm, render(r, rep), log)


def main(a, r, out):
    log = lambda s: print(s, file=out, flush=True)  # noqa: E731
    if not (a.plan or a.test):
        raise rnd.RoundError("give --plan (and --test to run the checks on the merged copy)")
    order = [x.strip() for x in a.order.split(",")] if a.order else None
    res = load_resolutions(a.resolutions) if getattr(a, "resolutions", None) else None
    rep = integrate(r, order, a.proposals, a.test, log, resolutions=res, with_reviews=bool(getattr(a, "with_reviews", False)))
    log("  %d patch(es), %d conflict(s), %d hot file(s), %d open dependenc(ies)" % (
        len(rep["patches"]), len(rep["conflicts"]), len(rep["hot_files"]), len(rep["dependencies"])))
    if a.write:
        log("  INTEGRATION.md: %s" % write(r, rep, log))
    else:
        log("  (add --write for INTEGRATION.md / INTEGRATION.json in %s)" % r["state_dir"])
    if rep["stale"]:
        log("  STALE: %d reason(s); exit 3" % len(rep["stale"]))
        return 3
    return 1 if rep["conflicts"] or (rep.get("test") and rep["test"]["exit"] != 0) else 0
