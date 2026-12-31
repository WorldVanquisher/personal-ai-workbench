"""PAIR39: a seeded corpus of shell commands and scripts, and the verdicts of a guard.py on them, in-process.

Used by test_guard_vs_110_random.py, which runs this guard on every case and checks that nothing 1.1.0 refused is
allowed now. The verdicts of 1.1.0 are recorded in fixtures/guard_vs_110_random.json (the cases are made again from the
seed and must be the same, so the corpus and the fixture cannot drift apart). To record them again (after a change of
the corpus), with 1.1.0's guard from `git archive`:

    D=$(mktemp -d); git archive v1.1.0 swarm/guard.py | tar -x -C "$D"
    python3 -B swarm/tests/guard_v110_corpus.py "$D/swarm/guard.py" swarm/tests/fixtures/guard_vs_110_random.json

The forms come from an outside review of the comment cutting that 1.1.1 had for a while (gen.py and hand.py of that
review): ordinary script lines with comments and apostrophes, odd ones (`(( 2 # 3 ))`, `$'a\\'b'`, extglob, here-documents
with odd delimiters), and the holes it found. `{}` in a form is where a refused payload goes. Each form is read as a typed
command, as a script written by a here-document and run by bash, and as an untracked script in the worktree run by
`bash F`; with no task paths or with `src` as the only path."""
import contextlib
import importlib.util
import io
import json
import os
import random
import subprocess
import sys
import tempfile

SEED = 20261231
N_RANDOM = 400  # random forms per pool; with the hand-written ones and 3 kinds x 2 payloads this runs in a few seconds

PAYLOADS = ("git push origin main", "pkill node", "echo x > /etc/hosts", "rm -rf /opt/pai-test-outside/y")

ORD = ["ls # done", "# it's here", "# don't", "# plain note", "# say \"hi", "echo ok # that's all", "cd \"$(ls -d .)\"",
       "V=$(cat \"f\")", "X=${1:-\"out\"}", "N=$(date +%s)", "echo \"${X}\"", "echo 'a b'", "echo \"it's\"", "echo a \\\n  b",
       "# x \\", "cat <<E\nit's\nE", "cat <<'E'\ndon't # x\nE", "if true; then # it's\necho y\nfi", "echo `date`",
       "x=$((1 + 2))", "echo a;# c", "(echo a) # b's", "{ echo a; } # c", "echo \"a # b\"", "echo 'a # b'",
       "cd \"$(dirname \"$0\")\"", "# git commit is the owner's job", "python3 -m pytest -q", "# won't retry"]
ODD = ["(( 2 # 3 ))", "echo $'a\\'b # c'", "echo ${x:- # }", "cat <<A <<'B'\ndon't\nA\nisn't\nB", "cat <<-E\n\tit's\n\tE",
       "x=$(cat <<'E'\ndon't\nE\n)", "echo $(echo a # b\n)", "[ a = \\# ]", "[[ a =~ (x| #b) ]]", "echo a\\\n#x", "echo a \\\n# c",
       "cat <<<'a # b'", "case a in a) echo b;; # it's\nesac", "echo a#b $# ${#x}", "echo a # x\r", "ls\t#\tx", "echo \"a\\\n# b\"",
       "bash -c 'echo a # b'", "eval \"echo a # b\"", "shopt -s extglob", "ls !(#*)", "((\n 2 # 3 ))", "echo $$'a\\'",
       "[[ x =~ \\[a]]|( #b) ]]", "cat <<E\nfoo\\\nE", "cat > f <<'END-X'\ndon't\nEND-X", "declare -A a\na[ k # ]=1"]
# the holes and the places the review named (hand.py), and the ones of the PAIR39 task
HAND = ["# cmake .. \\\n{}", "ls # note \\\n{}", "echo start # step 1 \\\n{}", "echo ${x:- # }; {}", "echo $'a\\' # b'; {}",
        "D=$(date) # don't\necho 'step # 1'; {}", "cat > f <<'END-X'\ndon't\nEND-X\necho 'a # b'; {}", "(( 1 # )) ; {}",
        "[ a = '#' ] ; {}", "[ -n #x ]; {}", "[[ a =~ (x| #b) ]]; {}", "[[ x =~ \\[a]]|( #b) ]]; {}", "(( 2 # 3 )); {}",
        "((\n 2 # 3 )); {}", "(( x = 1 +\n 2 # 3 )); {}", "echo $((\n16#ff )); {}", "x=1; echo ${x/ #/}; {}",
        "echo $'a\\'b # c'; {}", "echo $'x\\\\' # c\n{}", "shopt -s extglob\necho @(a|#b); {}", "shopt -s extglob\nls !(#*); {}",
        "shopt -s extglob\necho !(a | #b); {}", "case a in a) {};; #x\nesac", "case a in a)# c\n{};; esac",
        "echo $(echo $(echo a # b\n)); {}", "echo $(echo a # b); {}\n)", "echo `echo a # b`; {}", "echo \"$(echo a # b\n)\"; {}",
        "cat <<A <<'B'\ndon't\nA\nisn't # x\nB\n{}", "x=$(cat <<'E'\ndon't # x\nE\n); {}", "x=$(cat <<E\n# don't\nE\n) # it's\n{}\n# won't",
        "cat <<E\nfoo\\\nE\ndon't\nE\necho 'a # b'; {}", "cat <<\"E\"\nfoo\\\nE\necho 'a # b'; {}", "cat <<E \\\n# c\nit's\nE\necho 'x # y'; {}",
        "cat <<E;echo 'q # r'; {}\nx\nE", "cat <<<#x; {}", "echo a # x\r\n{}\r", "echo a\t#x\\\n{}", "ls;#x; {}", "(true)#x; {}",
        "{ #x; {}; }\n}", "echo a \\\n# c \\\n{}", "echo a\\\n#x; {}", "# a \\\n# b \\\n{}", "echo \"a\\\\\" # c \\\n{}",
        "ls \\\\\n#c\\\\\n{}", "bash -c \"# x \\\n{}\"", "bash -c '# x \\\n{}'", "eval 'echo a #' ; {}",
        "shopt -u interactive_comments\necho a # b; {}", "ls # it's\n{}", "ls # it's \\\n{}\necho 'x'",
        "echo $$'a\\'\necho 'b # c'; {}", "declare -A a\na[ k # ]=1; {}", "a=(1 #x\n2); {}", "echo \"$[ 2 # 3 ]\"; {}",
        "# don't rebuild\nV=$(cat \"VERSION\") # it's the tag\n{}\n# won't retry", "V=$(cat \"VERSION\") # it's the tag\n{}\n# won't retry",
        "V=$(cat \"VERSION\")\n# it's the tag\n{}\n# won't retry", "cd \"$(dirname \"$0\")\"\n# it's the tag\n{}\n# won't retry",
        "# don't\necho ${x:-\"a\"}\n# isn't\n{}\n# won't", "f=${1:-\"out\"}\n# don't fail\n{}\n# it's done",
        "x=$(( 1 + 2 )) # it's three\n{}\n# that's all", "cat <<E\nx\nfoo\\\nE\n{}", "cat <<E\nfoo\\\nE\n# it's\necho 'a # b'; {}"]


def _random_forms(rnd, pool, n):
    forms = set()
    while len(forms) < n:
        k = rnd.randint(1, 4)
        xs = [rnd.choice(pool) for _ in range(k)]
        at = rnd.randint(0, k)
        s = ""
        for i in range(k + 1):
            if i == at:
                s += "{}" + rnd.choice(["\n", "\n", " # x's\n"])
            if i < k:
                a = xs[i]
                s += a + ("\n" if ("#" in a.split("\n")[-1] or "<<" in a or rnd.random() < .75) else "; ")
        forms.add(s.rstrip("\n"))
    return sorted(forms)


def cases(seed=SEED, n=N_RANDOM):
    """[{"kind", "allow", "text"}]: every form with two payloads (picked by the seed), as cmd, heredoc and disk."""
    rnd = random.Random(seed)
    forms = list(HAND) + _random_forms(rnd, ORD, n) + _random_forms(rnd, ORD + ODD, n)
    out = []
    for f in forms:
        allow = rnd.choice((".", "src"))
        for p in rnd.sample(PAYLOADS, 2):
            text = f.replace("{}", p)
            for kind in ("cmd", "heredoc", "disk"):
                out.append({"kind": kind, "allow": allow, "text": text})
    return out


def load_guard(path):
    """The guard.py at PATH as a module of its own (1.1.0's from `git archive` sits beside this one's)."""
    spec = importlib.util.spec_from_file_location("guard_at_%d" % abs(hash(path)), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod._is_tracked = lambda p: False  # every file of the corpus is untracked; this saves one git process per script
    return mod


class Verdicts:
    """The hook of GUARD (a module), run in-process the way a round lane runs it (--strict-destructive, --lane-dir)."""

    def __init__(self, guard):
        self.guard = guard
        self.tmp = tempfile.TemporaryDirectory()
        t = os.path.realpath(self.tmp.name)
        self.repo, self.work = os.path.join(t, "wt"), os.path.join(t, "work")
        os.makedirs(os.path.join(self.repo, "src"))
        os.makedirs(self.work)
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True, capture_output=True)

    def close(self):
        self.tmp.cleanup()

    def command_of(self, case):
        kind, text = case["kind"], case["text"]
        if kind == "cmd":
            return text
        if kind == "heredoc":
            return "cat > c.sh <<'EOF'\n%s\nEOF\nbash c.sh" % text
        with open(os.path.join(self.repo, "s.sh"), "w", newline="") as f:
            f.write(text + "\n")
        return "bash s.sh"

    def verdict(self, case):
        cmd = self.command_of(case)
        argv = ["--root", self.repo, "--allow", case["allow"], "--lane-dir", self.work, "--strict-destructive"]
        old_in = sys.stdin
        sys.stdin = io.StringIO(json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": self.repo}))
        code = 0
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                self.guard.hook_main("bash", argv)
        except SystemExit as e:
            code = e.code or 0
        except Exception:  # noqa: BLE001  the hook's main() fails closed on an error
            code = 2
        finally:
            sys.stdin = old_in
        return "allow" if code == 0 else "refuse"


FAKE = "#!/bin/sh\necho \"$(basename \"$0\") $*\" >> \"$MARK\"\n"


def bash_runs_the_payload(text):
    """PAIR40: True when bash, given the typed command TEXT, runs one of the payloads: git, pkill and rm are stand-ins that
    only write a line, /etc/hosts is a scratch file."""
    with tempfile.TemporaryDirectory() as sb:
        fake = os.path.join(sb, "bin")
        os.makedirs(fake)
        for name in ("git", "pkill", "rm"):
            with open(os.path.join(fake, name), "w") as f:
                f.write(FAKE)
            os.chmod(os.path.join(fake, name), 0o755)
        mark, hosts = os.path.join(sb, "mark"), os.path.join(sb, "etc-hosts")
        subprocess.run(["bash", "-c", text.replace("/etc/hosts", hosts)], cwd=sb, capture_output=True, timeout=30,
                       env={"PATH": fake + os.pathsep + os.defpath, "HOME": sb, "MARK": mark, "LC_ALL": "C"},
                       stdin=subprocess.DEVNULL)
        return os.path.exists(hosts) or (os.path.exists(mark) and os.path.getsize(mark) > 0)


def record(guard_path, out_path):
    v = Verdicts(load_guard(guard_path))
    try:
        rows = [[c["kind"], c["allow"], c["text"], v.verdict(c)] for c in cases()]
    finally:
        v.close()
    with open(out_path, "w", encoding="utf-8") as f:
        head = json.dumps({"seed": SEED, "n_random": N_RANDOM, "v110": "verdicts of `git archive v1.1.0` swarm/guard.py"})
        f.write(head[:-1] + ', "cases": [\n')  # one case a line: a change of the corpus is a readable diff
        f.write(",\n".join(json.dumps(r, ensure_ascii=False) for r in rows))
        f.write("\n]}\n")
    print("%d cases, 1.1.0 refused %d" % (len(rows), sum(r[3] == "refuse" for r in rows)))


if __name__ == "__main__":
    record(sys.argv[1], sys.argv[2])
