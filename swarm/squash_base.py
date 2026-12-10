#!/usr/bin/env python3
"""Plan the rebase after a squash merge. Read-only: it prints the command, you run it.

    python3 -B swarm/squash_base.py --repo PATH --branch BRANCH --onto MAIN [--upstream COMMIT] [--json]

A squash merge puts one new commit on main, so a branch that was stacked on the merged work
still carries the old commits and a plain `git rebase main` replays them all. This walks the
first parents of MAIN, newest first, and looks for a commit whose tree is identical to the
tree of a commit on BRANCH's first-parent history. For such a pair (main commit S, branch
commit C) it prints

    git rebase --onto MAIN C BRANCH

with the number of commits that replays, the commits MAIN has after S, and where the replay
will stop: each commit is merged in turn, as the rebase would, up to the first conflict.
Nothing after that conflict is claimed, because it depends on how you resolve it; the files
that clash when the whole range is merged at once are listed beside it.

It does not guess. Only identical trees count: when main had moved before the squash merge,
the squash commit's tree is usually no branch commit's tree, and then no command is offered.
Every matching pair is listed; the first one is the newest on MAIN, then on BRANCH.
--upstream COMMIT checks an upstream you already have in mind and says how many commits a
rebase from it would replay.

Nothing in the repository is written: no ref, no index, no worktree and no new object (the
trial merges go to a temporary object directory that is removed afterwards). Git may refresh
the modification time of an object that already exists. Nothing is fetched.
The trial merges use `git merge-tree` (Git 2.38 or later). It reads the merge attributes
(`.gitattributes`, `merge=` drivers) from the checkout in --repo, not from the commits being
replayed, so if those differ from what main has, the prediction can be wrong in either
direction. A repository that uses merge attributes should read the prediction with that in mind.

Exit: 0 a command is printed, or no rebase is needed; 1 no identical tree was found, or the
--upstream commit is not in the branch's history; 2 usage, or the repository could not be read.
Standard library only.
"""
import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import gitprep  # noqa: E402

SCHEMA = "pai_squash_base_v1"
PREDICT_CANDIDATES = 5   # trial merges for this many pairs, newest first
PREDICT_COMMITS = 500    # and for a replay of at most this many commits
SHOW = 20                # lines of a long list in the text output
# Variables that would point git somewhere else than --repo.
REDIRECTS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
             "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE")
# The throwaway commits of the trial merges; they never reach the repository.
TRIAL = {"GIT_AUTHOR_NAME": "squash-base", "GIT_AUTHOR_EMAIL": "squash-base@localhost",
         "GIT_COMMITTER_NAME": "squash-base", "GIT_COMMITTER_EMAIL": "squash-base@localhost",
         "GIT_AUTHOR_DATE": "@0 +0000", "GIT_COMMITTER_DATE": "@0 +0000"}


class SquashError(Exception):
    pass


class Unpredictable(Exception):
    pass


class Repo:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        if not os.path.isdir(self.path):
            raise SquashError("%s is not a directory" % self.path)
        p = self.run("rev-parse", "--path-format=absolute", "--git-path", "objects")
        if p.returncode != 0:
            raise SquashError("%s is not inside a Git repository: %s" % (self.path, p.stderr.strip()[-200:]))
        self.objects = p.stdout.rstrip("\n")

    def run(self, *args, env=None, input=None, cwd=None):
        e = {k: v for k, v in os.environ.items() if k not in REDIRECTS}
        # no index refresh, no prompt, and no lazy fetch in a partial clone
        e.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="",
                 LC_ALL="C")
        e.update(env or {})
        try:
            return subprocess.run([gitprep.git_bin(), "-C", cwd or self.path, "-c", "core.fsmonitor=false"] + list(args),
                                  capture_output=True, encoding="utf-8", errors="surrogateescape", env=e,
                                  input=input if input is not None else "", timeout=300)
        except (OSError, subprocess.TimeoutExpired) as x:
            raise SquashError("git %s: %s" % (args[0], x))

    def out(self, *args, **kw):
        p = self.run(*args, **kw)
        if p.returncode != 0:
            raise SquashError("git %s failed: %s" % (args[0], p.stderr.strip()[-300:]))
        return p.stdout.rstrip("\n")

    def commit(self, name):
        p = self.run("rev-parse", "--verify", "--quiet", "--end-of-options", name + "^{commit}")
        return p.stdout.strip() if p.returncode == 0 else None

    def is_ancestor(self, a, b):
        p = self.run("merge-base", "--is-ancestor", a, b)
        if p.returncode not in (0, 1):
            raise SquashError("git merge-base failed: %s" % p.stderr.strip()[-300:])
        return p.returncode == 0

    def first_parents(self, sha):
        """[(commit, tree, subject)] along the first parents of sha, newest first."""
        text = self.out("rev-list", "--first-parent", "--format=%H %T %s", sha)
        return [tuple(l.split(" ", 2)) for l in text.split("\n") if not l.startswith("commit ")]

    def tree(self, sha):
        return self.out("rev-parse", "--verify", sha + "^{tree}")

    def subject(self, sha):
        return self.out("log", "-1", "--no-show-signature", "--format=%s", sha)

    def listing(self, *args):
        text = self.out("rev-list", *args)
        return text.splitlines() if text else []

    def config_on(self, key):
        p = self.run("config", "--get", key)
        return p.returncode == 0 and p.stdout.strip().lower() not in ("", "false", "no", "off", "0")

    def worktrees(self):
        res, cur = [], None
        for line in self.out("worktree", "list", "--porcelain").splitlines():
            if line.startswith("worktree "):
                cur = {"path": line[9:], "branch": None, "bare": False}
                res.append(cur)
            elif cur is not None and line.startswith("branch refs/heads/"):
                cur["branch"] = line[len("branch refs/heads/"):]
            elif cur is not None and line == "bare":
                cur["bare"] = True
        for w in res:
            if not w["branch"] and not w["bare"] and os.path.isdir(w["path"]):
                w["branch"] = self.rebasing(w["path"])
        return res

    def rebasing(self, path):
        """The branch a worktree is in the middle of rebasing: git still counts it as used there."""
        p = self.run("rev-parse", "--absolute-git-dir", cwd=path)
        if p.returncode == 0:
            for d in ("rebase-merge", "rebase-apply"):
                try:
                    with open(os.path.join(p.stdout.rstrip("\n"), d, "head-name"), encoding="utf-8",
                              errors="surrogateescape") as f:
                        name = f.read().strip()
                except OSError:
                    continue
                if name.startswith("refs/heads/"):
                    return name[len("refs/heads/"):]
        return None

    def worktree_problems(self, path):
        """Why `git rebase` would refuse in this worktree."""
        if not os.path.isdir(path):
            return ["the worktree %s is missing: git refuses to rebase its branch until it is pruned or restored" % path]
        res = []
        p = self.run("status", "--porcelain=v1", "--untracked-files=no", cwd=path)
        if p.returncode != 0:
            return ["git status failed in %s" % path]
        n = len(p.stdout.splitlines())
        if n:
            res.append("%s has uncommitted changes (%d path(s)): git rebase refuses until they are committed or put "
                       "aside%s" % (path, n, " (rebase.autoStash is set, so it would stash them itself)"
                                    if self.config_on("rebase.autoStash") else ""))
        gd = self.out("rev-parse", "--absolute-git-dir", cwd=path)
        busy = [label for name, label in gitprep.IN_PROGRESS if os.path.lexists(os.path.join(gd, name))]
        if busy:
            res.append("a Git operation is in progress in %s (%s)" % (path, ", ".join(busy)))
        return res


class Trial:
    """Trial merges whose objects go to a temporary directory that borrows the repository's."""

    def __init__(self, repo):
        self.repo = repo

    def __enter__(self):
        self.tmp = tempfile.mkdtemp(prefix="pai-squash-trial-")
        try:
            os.makedirs(os.path.join(self.tmp, "info"))
            with open(os.path.join(self.tmp, "info", "alternates"), "w", encoding="utf-8",
                      errors="surrogateescape") as f:
                f.write(self.repo.objects + "\n")
        except OSError:
            shutil.rmtree(self.tmp, ignore_errors=True)
            raise
        self.env = dict(TRIAL, GIT_OBJECT_DIRECTORY=self.tmp)
        return self

    def __exit__(self, *exc):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def git(self, *args):
        p = self.repo.run(*args, env=self.env)
        if p.returncode != 0:
            raise Unpredictable("git %s failed: %s" % (args[0], p.stderr.strip()[-200:]))
        return p.stdout.rstrip("\n")

    def merge(self, base, ours, theirs):
        """Three-way merge of trees: (result tree, conflicted paths)."""
        b = self.git("commit-tree", "-m", "base", base)
        o = self.git("commit-tree", "-m", "ours", "-p", b, ours)
        t = self.git("commit-tree", "-m", "theirs", "-p", b, theirs)
        p = self.repo.run("merge-tree", "--write-tree", "-z", "--name-only", "--no-messages", o, t, env=self.env)
        parts = [x for x in p.stdout.split("\0") if x]
        if p.returncode not in (0, 1) or not parts:
            raise Unpredictable("git merge-tree failed (Git 2.38 or later is needed): %s" % p.stderr.strip()[-200:])
        files = sorted(set(parts[1:]))
        if p.returncode == 1 and not files:
            raise Unpredictable("git merge-tree reported a conflict without naming a file")
        return parts[0], files


def predict(repo, onto, upstream, branch, commits):
    """What replaying `commits` (oldest first) onto `onto` does, up to the first conflict."""
    res = {"available": False, "reason": None, "stop": None, "conflict_files": [], "whole_range_files": [],
           "dropped_empty": 0, "result_tree": None}
    if len(commits) > PREDICT_COMMITS:
        res["reason"] = "%d commits to replay, more than the %d this simulates" % (len(commits), PREDICT_COMMITS)
        return res
    try:
        with Trial(repo) as trial:
            current, dropped = repo.tree(onto), 0
            empty = trial.git("mktree")
            for n, sha in enumerate(commits, 1):
                parents = repo.out("rev-list", "--parents", "-n", "1", sha).split()[1:]
                before = repo.tree(parents[0]) if parents else empty
                after = repo.tree(sha)
                if before == current:
                    result, files = after, []
                else:
                    result, files = trial.merge(before, current, after)
                if files:
                    res["stop"] = {"sha": sha, "subject": repo.subject(sha), "position": n, "files": files}
                    break
                if result == current and after != before:
                    dropped += 1  # its change is already there: the rebase drops it
                current = result
            whole = trial.merge(repo.tree(upstream), repo.tree(onto), repo.tree(branch))[1]
    except (Unpredictable, OSError) as x:
        return dict(res, stop=None, reason=str(x))
    res.update(available=True, dropped_empty=dropped, whole_range_files=whole)
    if res["stop"]:
        res["conflict_files"] = sorted(set(res["stop"]["files"]) | set(whole))
    else:
        res["result_tree"] = current
    return res


def resolve_branch(repo, name):
    """(commit, local branch name or None)."""
    short = name[len("refs/heads/"):] if name.startswith("refs/heads/") else name
    if short == "HEAD":
        p = repo.run("symbolic-ref", "--quiet", "--short", "HEAD")
        if p.returncode == 0:
            short = p.stdout.strip()
    if short != "HEAD" and gitprep.valid_branch(short):
        sha = repo.commit("refs/heads/" + short)  # a branch wins over a tag of the same name, as for git rebase
        if sha:
            return sha, short
    sha = repo.commit(name)
    if not sha:
        raise SquashError("--branch %r is not a commit in %s" % (name, repo.path))
    return sha, None


def command_for(repo, onto, upstream, branch_sha, local):
    """(argv, warnings, note) of the owner-run rebase onto `onto` from `upstream`."""
    warnings, note = [], None
    trees = repo.worktrees()
    holder = next((w for w in trees if local and w["branch"] == local), None)
    flags = []
    if repo.config_on("rebase.rebaseMerges"):
        flags.append("--no-rebase-merges")
    if repo.config_on("rebase.updateRefs"):
        warnings.append("rebase.updateRefs is set: the command also moves other local branches that point at "
                        "replayed commits")
    if holder:
        where = holder["path"]
        note = "%s is checked out in %s, so the command rebases that worktree" % (local, where)
        warnings += repo.worktree_problems(where)
    else:
        where = repo.path
        if repo.run("rev-parse", "--is-inside-work-tree").stdout.strip() != "true":
            warnings.append("%s is not a worktree and git rebase needs one: run the command with -C set to a worktree"
                            % where)
        else:
            note = "the command switches the checkout in %s to what it rebases" % where
            warnings += repo.worktree_problems(repo.out("rev-parse", "--show-toplevel"))
    if not local:
        warnings.append("%s was not given as a local branch: the rebase leaves a detached HEAD and moves no branch"
                        % branch_sha[:12])
    # the branch is always named: the command still means it if that worktree has since switched to another one
    return ["git", "-C", where, "rebase"] + flags + ["--onto", onto, upstream, local or branch_sha], warnings, note


def candidate(repo, onto, branch_sha, local, main_chain, index, upstream, simulate):
    main_commit, tree, main_subject = main_chain[index]
    span = "%s..%s" % (upstream, branch_sha)
    commits = repo.listing("--reverse", "--topo-order", "--no-merges", span)
    merges = len(repo.listing("--merges", span))
    argv, warnings, note = command_for(repo, onto, upstream, branch_sha, local)
    if merges:
        warnings.insert(0, "%d merge commit(s) after the matched commit: the rebase drops them and replays the other "
                           "commits one by one, so conflicts resolved inside a merge can come back" % merges)
    already = len(commits) - len(repo.listing("--no-merges", span, "^" + onto))
    if already:
        warnings.insert(0, "%d of the commits to replay are already contained in the target (the branch merged it "
                           "after the matched commit): the command replays them again and can stop on them. Compare "
                           "with a plain `git rebase %s %s` before running it" % (already, onto, local or branch_sha))
    return {"upstream": upstream, "upstream_subject": repo.subject(upstream),
            "main_commit": main_commit, "main_subject": main_subject, "tree": tree,
            "replay_count": len(commits), "merge_count": merges,
            "main_after_count": index,
            "main_after": [{"sha": s, "subject": subject} for s, _, subject in main_chain[:index]],
            "argv": argv, "command": " ".join(shlex.quote(a) for a in argv), "note": note, "warnings": warnings,
            "prediction": predict(repo, onto, upstream, branch_sha, commits) if simulate else
            {"available": False, "reason": "only the %d newest pairs are simulated" % PREDICT_CANDIDATES,
             "stop": None, "conflict_files": [], "whole_range_files": [], "dropped_empty": 0, "result_tree": None}}


def replayed(repo, upstream, branch_sha):
    """Commits a rebase from `upstream` picks: like git, without those whose patch upstream already has."""
    return len(repo.listing("--no-merges", "--cherry-pick", "--right-only", "%s...%s" % (upstream, branch_sha)))


def check_upstream(repo, name, branch_sha, found):
    sha = repo.commit(name)
    if not sha:
        raise SquashError("--upstream %r is not a commit in %s" % (name, repo.path))
    return {"given": name, "sha": sha, "in_branch": repo.is_ancestor(sha, branch_sha),
            "replay_count": replayed(repo, sha, branch_sha),
            "matches_candidate": any(c["upstream"] == sha for c in found)}


def plan(path, branch, onto, upstream=None):
    repo = Repo(path)
    branch_sha, local = resolve_branch(repo, branch)
    onto_sha = repo.commit(onto)
    if not onto_sha:
        raise SquashError("--onto %r is not a commit in %s" % (onto, repo.path))
    info = {"schema": SCHEMA, "repository": repo.path,
            "branch": {"given": branch, "name": local, "sha": branch_sha},
            "onto": {"given": onto, "sha": onto_sha},
            "status": None, "candidates": [], "upstream_check": None, "warnings": []}
    if repo.out("rev-parse", "--is-shallow-repository") == "true":
        info["warnings"].append("this is a shallow clone: history beyond its depth was not searched")
    if repo.is_ancestor(branch_sha, onto_sha):
        info["status"] = "contained"
    elif repo.is_ancestor(onto_sha, branch_sha):
        info["status"] = "not-needed"
        info["ahead"] = len(repo.listing("%s..%s" % (onto_sha, branch_sha)))
    else:
        main_chain, ours = repo.first_parents(onto_sha), repo.first_parents(branch_sha)
        on_branch = {s for s, _, _ in ours}
        by_tree = {}
        for sha, tree, _ in ours:
            by_tree.setdefault(tree, []).append(sha)
        for index, (main_commit, tree, _) in enumerate(main_chain):
            if main_commit in on_branch:
                break  # from here down the two histories are the same commits
            for sha in by_tree.get(tree, ()):
                if not repo.is_ancestor(sha, onto_sha):
                    info["candidates"].append(candidate(repo, onto_sha, branch_sha, local, main_chain, index, sha,
                                                        len(info["candidates"]) < PREDICT_CANDIDATES))
        info["status"] = "rebase" if info["candidates"] else "not-found"
        if not info["candidates"]:
            p = repo.run("merge-base", onto_sha, branch_sha)
            base = p.stdout.strip() if p.returncode == 0 else None
            info["merge_base"] = base
            info["plain_rebase_count"] = replayed(repo, onto_sha, branch_sha)
    if upstream:
        info["upstream_check"] = check_upstream(repo, upstream, branch_sha, info["candidates"])
    return info


def exit_code(info):
    up = info["upstream_check"]
    return 1 if info["status"] == "not-found" or (up and not up["in_branch"]) else 0


# ---------------------------------------------------------------- text

def clean(text):
    """One printable line: a subject or a path cannot drive the terminal."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)


def count(n, what="commit"):
    return "%d %s%s" % (n, what, "" if n == 1 else "s")


def listed(rows):
    out = ["    " + r for r in rows[:SHOW]]
    if len(rows) > SHOW:
        out.append("    ... and %d more (--json lists them all)" % (len(rows) - SHOW))
    return out


def render_prediction(c):
    p = c["prediction"]
    if not p["available"]:
        return ["  conflicts      NOT PREDICTED: %s" % clean(p["reason"])]
    if p["stop"]:
        s = p["stop"]
        out = ["  conflicts      the rebase stops at commit %d of %d, %s %s, in:"
               % (s["position"], c["replay_count"], s["sha"][:12], clean(s["subject"]))]
        out += listed([clean(f) for f in s["files"]])
        out.append("                 commits after it are not simulated: they depend on how you resolve this one")
        other = [f for f in p["whole_range_files"] if f not in s["files"]]
        if other:
            out.append("                 merging the whole range at once also clashes in:")
            out += listed([clean(f) for f in other])
        return out
    out = ["  conflicts      none: each commit was merged in turn without one"]
    if p["dropped_empty"]:
        out.append("                 %s become empty (already in main) and are dropped by the rebase"
                   % count(p["dropped_empty"]))
    return out


def render(info):
    b, o = info["branch"], info["onto"]
    name = clean(b["name"] or b["given"])
    out = ["repository       %s" % clean(info["repository"]),
           "branch           %s %s" % (name, b["sha"]),
           "onto             %s %s" % (clean(o["given"]), o["sha"])]
    out += ["WARNING          %s" % clean(w) for w in info["warnings"]]
    if info["status"] == "contained":
        out.append("result           %s is already contained in %s: it has no commits of its own to rebase"
                   % (name, clean(o["given"])))
    elif info["status"] == "not-needed":
        out.append("result           no rebase needed: %s already builds on %s (%s on top)"
                   % (name, clean(o["given"]), count(info["ahead"])))
    elif info["status"] == "not-found":
        out.append("result           no commit on the first parents of %s has the same tree as a commit of %s that "
                   "it does not contain" % (clean(o["given"]), name))
        out.append("merge base       %s" % (info["merge_base"] or "none: the two share no history"))
        out.append("                 a plain rebase onto %s would replay %s. No command is offered: if part of the "
                   "branch was squash-merged after main had moved, find the last merged commit yourself and check it "
                   "with --upstream." % (clean(o["given"]), count(info["plain_rebase_count"])))
    else:
        many = len(info["candidates"])
        if many > 1:
            out.append("result           %d candidates: identical trees, newest on main first. Read them before "
                       "choosing; the first one replays from the newest match." % many)
        else:
            out.append("result           one pair of identical trees")
        for i, c in enumerate(info["candidates"], 1):
            out += ["", "candidate %d" % i,
                    "  on main        %s %s" % (c["main_commit"], clean(c["main_subject"])),
                    "  on the branch  %s %s" % (c["upstream"], clean(c["upstream_subject"])),
                    "  replays        %s%s" % (count(c["replay_count"]), "" if c["replay_count"] else
                                               ": nothing is left to replay, the branch only moves to %s"
                                               % clean(o["given"])),
                    "  main since     %s after the matched one%s" % (count(c["main_after_count"]),
                                                                     ":" if c["main_after"] else "")]
            out += listed(["%s %s" % (m["sha"][:12], clean(m["subject"])) for m in c["main_after"]])
            out += render_prediction(c)
            out += ["  WARNING        %s" % clean(w) for w in c["warnings"]]
            if c["note"]:
                out.append("  note           %s" % clean(c["note"]))
            out.append("  command        %s" % c["command"])
    up = info["upstream_check"]
    if up:
        out.append("")
        if up["in_branch"]:
            out.append("--upstream       %s is in the history of %s: a rebase from it replays %s%s"
                       % (up["sha"][:12], name, count(up["replay_count"]),
                          " (it is a candidate above)" if up["matches_candidate"] else
                          "; it is not one of the matches above"))
        else:
            out.append("--upstream       %s is not in the history of %s. Do not use it: git rebase --onto %s %s would "
                       "replay %s, everything on the branch that it does not contain."
                       % (up["sha"][:12], name, o["sha"][:12], up["sha"][:12], count(up["replay_count"])))
    if info["status"] == "rebase":
        unpredicted = any(not c["prediction"]["available"] for c in info["candidates"])
        out += ["", "Nothing was changed. Run the command yourself%s." % (
            "; where it says NOT PREDICTED, nothing is claimed about conflicts" if unpredicted
            else "; it was predicted for exactly the commits above")]
    return "\n".join(out)


def parser():
    ap = argparse.ArgumentParser(prog="squash_base.py", description="Plan the rebase after a squash merge (read-only): "
                                 "find the branch commit whose tree is on main and print git rebase --onto.")
    ap.add_argument("--repo", default=".", help="the repository or one of its worktrees (default: here)")
    ap.add_argument("--branch", required=True, help="the branch to move onto main")
    ap.add_argument("--onto", required=True, metavar="MAIN", help="the commit or ref it should build on")
    ap.add_argument("--upstream", metavar="COMMIT", help="check an upstream you have in mind")
    ap.add_argument("--json", action="store_true")
    return ap


def main(argv=None):
    a = parser().parse_args(argv)
    try:
        info = plan(a.repo, a.branch, a.onto, a.upstream)
    except SquashError as e:
        print("squash_base: %s" % clean(str(e)), file=sys.stderr)
        return 2
    text = json.dumps(info, indent=1) if a.json else render(info)
    sys.stdout.write(text.encode("utf-8", "replace").decode("utf-8") + "\n")
    return exit_code(info)


if __name__ == "__main__":
    sys.exit(main())
