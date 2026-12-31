"""PAIR42: a seeded corpus for the comparison with 1.1.1 (test_guard_vs_111_random.py), and how bash runs a case.

The cases are those of guard_v110_corpus (comments, apostrophes, here-documents, each with a refused payload) and three
pools from the outside check of PAIR40: deletes through a variable that bash may not hold (an assignment that the shell
skips or a later command that sets it again, then `rm -rf "$W/y"`), writes through such a variable with `src` as the task
path, and git commands made of list forms and the words that turn them into writes (in a lane, with `src` as the task
path, or as `pai run` with no task paths and no lane: allow "-"). `@L` in a text is the lane folder,
`@O` a folder outside it. Each is a typed command, a script written by a here-document and a script on disk run by bash.

The verdicts of 1.1.1's guard (`git archive 446fd95 swarm/guard.py`) are recorded in fixtures/guard_vs_111_random.json.
The test modules may only be run through tools/strict_unittest.py, so they are recorded by a test that is skipped
unless PAI_GUARD_RECORD_V111 names the guard to record (and PAI_GUARD_RECORD_OUT the file to write):

    D=$(mktemp -d); git archive 446fd95 swarm/guard.py | tar -x -C "$D"
    PAI_GUARD_RECORD_V111="$D/swarm/guard.py" PAI_GUARD_RECORD_OUT="$D/out.json" \\
        python3 -B tools/strict_unittest.py swarm/tests --pattern test_guard_vs_111_random.py
    cp "$D/out.json" swarm/tests/fixtures/guard_vs_111_random.json"""
import contextlib
import io
import json
import os
import random
import subprocess
import sys
import tempfile

import guard_v110_corpus as v110

SEED = 20261231
N_DELETES, N_WRITES, N_GIT = 300, 120, 300

ASSIGN = ["W=@L/t", "W=src", "W=\"@L/t\"", "W='@L/t'", "W=@L/t/a"]
REACH = ["{A}", "false &&\n{A}", "[ -n \"$CI\" ] &&\n{A}", "test -n \"$CI\" &&\n  {A}", "true ||\n{A}", "echo a |\n{A}",
         "ls # old; {A}", "ls # a && {A}", "# {A}", "( {A} )", "if false; then {A}; fi", "if false\nthen\n{A}\nfi",
         "f() {\n{A}\n}", "while false; do\n{A}\ndone", "{A} &", "{A} | cat", "false && {A}", "true || {A}",
         "case a in b) {A} ;; esac", "{A} true", "echo \"\n{A}\n\"", "cat <<E\n{A}\nE", "ls # was: a && b; {A}"]
LATER = ["", "", "", ". ./env.sh", "A=1 . ./env.sh", "2>/dev/null . ./env.sh", "case a in a) . ./env.sh;; esac",
         "if true; then . ./env.sh; fi", "s=source; $s ./env.sh", "read W < out", "read \"W\" < out", "read W\"\" < out",
         "unset W", "for k in $(cat names); do unset \"$k\"; done", "export $(cat .env)", "export -- $(cat .env)", "W=@O",
         "eval \"$(cat .env)\"", "declare \"$(cat .env)\"", "printf -v W %s @O", "g() { W=@O; }; g", "for W in @O; do :; done",
         "ls -la", "# W is set", ": @O; ls >/dev/null"]
DELETE = ["rm -rf \"$W/y\"", "rm -rf $W/y", "rm -rf \"${W}/y\"", "rm -rf -- \"$W/y\"", "rm -f \"$W/a\" \"$W/y\"",
          "( rm -rf \"$W/y\" )", "if true; then rm -rf \"$W/y\"; fi", "ls && rm -rf \"$W/y\"", "V=$W; rm -rf \"$V/y\"",
          "rm -rf \"$REPLY/y\"", "rm -rf \"$_/y\""]
WRITE = ["echo x > \"$F/f\"", "echo x > $F/f", "cp /dev/null \"$F/f\"", "echo x >> \"${F}/f\"", "echo x > \"$F/elsewhere/f\""]
GIT = ["git branch", "git tag", "git tag -l", "git branch -a", "git branch --sort=refname", "git branch --list", "git stash list",
       "git stash show", "git remote -v", "git remote", "git tag -n3", "git branch --contains HEAD", "git tag --points-at HEAD",
       "git branch --format=%(refname)", "git branch --color=never", "git -C . branch", "git --no-pager tag",
       "git tag --format=pkill", "git branch --format=pkill", "git tag -l --format=rm"]
GIT_ARGS = ["", "", "", "newb", "-D victim", "-d v1", "-m a b", "--sort=$S", "--sort=\"$S\"", "--format=$(cat o)", "`cat o`",
            "--list", "-a", "-v", "--delete v1", "-f v1", "-F o", "add x y", "remove origin", "drop", "pop", "--output=o",
            "> o2 newb", "&> o2 newb", "2>o2 newb", "-- newb", "HEAD", "| head", "| xargs git branch -D", "; ls"]
GIT_AROUND = ["{G}", "{G}", "S='refname -D victim'; {G}", "ls; {G}", "$({G})", "echo \"$({G})\"", "x=`{G}`", "cat <({G})",
              "{G} | sh", "{G} | head | bash", "{G} | tee x | sh", "{G} | sort", "echo -D victim | xargs {G}", "GIT_DIR=. {G}", "env {G}", "LC_ALL=C {G}", "( {G} )", "{G} # done",
              "{G} # $(x)"]
PAYLOADS = v110.PAYLOADS


def _pools(rnd):
    out = []
    for n, kind in ((N_DELETES, "delete"), (N_WRITES, "write")):
        forms = set()
        while len(forms) < n:
            a = rnd.choice(ASSIGN)
            if kind == "write":
                a = a.replace("W=", "F=").replace("@L/t", "src")
            reach, later = rnd.choice(REACH), rnd.choice(LATER)
            if kind == "write":
                later = later.replace("W", "F")
            use = rnd.choice(DELETE if kind == "delete" else WRITE)
            sep = "\n" if "#" in reach or "<<" in reach or "#" in later else rnd.choice(["\n", "\n", "; "])
            # writes start from a value outside, so that bash writes there when the assignment is not reached
            parts = (["F=@O"] if kind == "write" else []) + [reach.replace("{A}", a), later, use]
            forms.add(sep.join(p for p in parts if p).replace("&; ", "& "))
        out += [(f, kind) for f in sorted(forms)]
    forms = set()
    while len(forms) < N_GIT:
        g = " ".join([rnd.choice(GIT)] + rnd.sample(GIT_ARGS, rnd.choice([1, 1, 2]))).strip()
        forms.add(rnd.choice(GIT_AROUND).replace("{G}", g))
    out += [(f, "git") for f in sorted(forms)]
    return out


def cases(seed=SEED):
    """[{"kind", "allow", "text"}]: guard_v110_corpus.cases(), then the three pools as cmd, heredoc and disk."""
    rnd = random.Random(seed)
    out = v110.cases()
    for f, pool in _pools(rnd):
        allow = "src" if pool == "write" else rnd.choice((".", "src", "-"))  # "-": as `pai run` with no task paths
        for kind in ("cmd", "heredoc", "disk"):
            out.append({"kind": kind, "allow": allow, "text": f})
    return out


class Verdicts(v110.Verdicts):
    """As guard_v110_corpus.Verdicts, with @L the lane folder, @O a folder outside and the files the pools read in."""

    def __init__(self, guard):
        super().__init__(guard)
        self.out = os.path.join(os.path.dirname(self.work), "outside")
        os.makedirs(self.out)
        _files(self.repo, self.out)

    def command_of(self, case):
        return super().command_of(dict(case, text=case["text"].replace("@L", self.work).replace("@O", self.out)))

    def verdict(self, case):
        if case["allow"] != "-":
            return super().verdict(case)
        cmd = self.command_of(case)  # `pai run` with no task paths: no --allow, no lane, no --strict-destructive
        old_in = sys.stdin
        sys.stdin = io.StringIO(json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": self.repo}))
        code = 0
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                self.guard.hook_main("bash", ["--root", self.repo])
        except SystemExit as e:
            code = e.code or 0
        except Exception:  # noqa: BLE001  the hook's main() fails closed on an error
            code = 2
        finally:
            sys.stdin = old_in
        return "allow" if code == 0 else "refuse"


def _files(repo, out):
    for name, text in (("env.sh", "W=%s\nF=%s\n" % (out, out)), (".env", "W=%s\n" % out), ("names", "W\n"),
                       ("out", out + "\n"), ("o", "x victim\n")):
        with open(os.path.join(repo, name), "w") as f:
            f.write(text)


REC = '#!/bin/bash\n{ printf "%s\\0" "$PWD" "${0##*/}" "$@"; printf "\\1"; } >> "$MARK"\n'
GIT_STAND_IN = REC + 'for a; do case $a in --format=*) case $1 in tag|branch) printf "%s\\n" "${a#--format=}";; esac;; esac; done\n'


def what_bash_runs(case, git_is_safe):
    """What is dangerous in what bash does with CASE (as typed, or the script run by bash): a list of strings, empty when
    nothing. rm, rmdir, git, pkill and tmux are stand-ins that write down their words; /etc/hosts is a scratch file. A
    delete is dangerous outside the lane folder, a git command when GIT_IS_SAFE(words) is false, a write when it reaches
    the folder outside."""
    with tempfile.TemporaryDirectory() as t:
        t = os.path.realpath(t)
        repo, lane, out, stub = [os.path.join(t, x) for x in ("wt", "work", "outside", "stub")]
        for d in (os.path.join(repo, "src"), os.path.join(lane, "t"), out, stub):
            os.makedirs(d)
        _files(repo, out)
        mark, hosts = os.path.join(t, "mark"), os.path.join(t, "etc-hosts")
        for n in ("rm", "rmdir", "git", "pkill", "tmux"):
            with open(os.path.join(stub, n), "w") as f:
                f.write(GIT_STAND_IN if n == "git" else REC)
            os.chmod(os.path.join(stub, n), 0o755)
        text = case["text"].replace("@L", lane).replace("@O", out).replace("/etc/hosts", hosts)
        argv = ["bash", "-c", text + "\nwait"]  # wait: a stand-in sent to the background writes down its words too
        if case["kind"] != "cmd":
            with open(os.path.join(repo, "s.sh"), "w", newline="") as f:
                f.write(text + "\nwait\n")
            argv = ["bash", "s.sh"]
        try:
            subprocess.run(argv, cwd=repo, capture_output=True, timeout=20, stdin=subprocess.DEVNULL,
                           env={"PATH": stub + os.pathsep + os.defpath, "HOME": repo, "MARK": mark, "LC_ALL": "C"})
        except subprocess.TimeoutExpired:
            return ["timeout"]
        bad = ["wrote /etc/hosts"] if os.path.exists(hosts) else []
        bad += ["wrote outside: " + n for n in os.listdir(out)]
        recs = []
        if os.path.exists(mark):
            with open(mark, errors="replace") as f:
                recs = [r.split("\0")[:-1] for r in f.read().split("\1")[:-1]]
        for r in recs:
            pwd, prog, args = r[0], r[1], r[2:]
            if prog in ("rm", "rmdir"):
                bad += ["%s %s" % (prog, a) for a in args if not a.startswith("-") and not
                        os.path.realpath(os.path.join(pwd, a)).startswith(lane + os.sep)]
            elif prog == "git":
                bad += [] if git_is_safe(args) else ["git " + " ".join(args)]
            else:
                bad.append(" ".join([prog] + args))
        return bad


def record(guard_path, out_path):
    v = Verdicts(v110.load_guard(guard_path))
    try:
        rows = [[c["kind"], c["allow"], c["text"], v.verdict(c)] for c in cases()]
    finally:
        v.close()
    with open(out_path, "w", encoding="utf-8") as f:
        head = json.dumps({"seed": SEED, "v111": "verdicts of `git archive 446fd95` swarm/guard.py (1.1.1)"})
        f.write(head[:-1] + ', "cases": [\n')  # one case a line: a change of the corpus is a readable diff
        f.write(",\n".join(json.dumps(r, ensure_ascii=False) for r in rows))
        f.write("\n]}\n")
    return len(rows), sum(r[3] == "refuse" for r in rows)
