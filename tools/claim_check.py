#!/usr/bin/env python3
"""tools/claim_check.py: check what the commits of a range say about their tests, by experiment on throwaway copies.

    python3 -B tools/claim_check.py --repo . --range BASE..HEAD [--test-cmd CMD] [--mutate FILE [--lines A-B]] [--json]

A review that reads "this test guards the fix" can be checked by a program. For every non-merge commit of the range:

  fix (it changes product files and test files): the product files are put back to the parent's version in a copy of
      the commit, and the tests are run. They must fail ("verified"); when they still pass the commit's test does not
      guard its change ("contradicted"). The commit itself must pass first, or nothing is concluded.
  tests only (no product file): for each --mutate FILE that exists in the commit, a small set of AST mutations is made
      in the copy (delete a call statement, flip a comparison, change an integer constant, True <-> False, return at
      the start of a function) and the tests are run once for each. A mutant that the tests do not notice "survives";
      survivors are listed (some may be equivalent mutations, which no tool can tell from a gap). No survivor and at
      least one killed mutant is "verified"; a survivor is "contradicted"; no mutation possible is "unverifiable".
  static (every changed Python test file, unless --no-static): swarm/round_testdiff.py compares the old and the new
      file and a rejection is a contradiction; an assertion that only compares constants (a literal with a literal, a
      module constant with a literal) cannot depend on anything the code does and is a contradiction too.
  product files without a test, or a run that cannot be made (no baseline pass, a timeout): "unverifiable".

--test-cmd is run in the copy; {modules} is the dotted module names of the commit's changed test files and {tests} the
paths (default `python3 -m unittest {modules}`). Output is by verdict: verified / contradicted / unverifiable; with
--json the same as one object. Exit 0 with no contradiction, 1 with one, 2 for a bad call.

The test command gets the caller's environment without the PAI_* variables (an ambient configuration would decide
what a test sees, as tools/verify.py's isolation does) and a TMPDIR inside the run's folder.

It does not isolate HOME: the test command runs with the caller's HOME. Used on PAI's own tests, which can write a usage
ledger under ~/.cache, give it a folder of its own: `HOME=<empty folder> python3 -B tools/claim_check.py ...`.

--mutate is for product files. Mutating a test file only makes sense for a helper inside it (limit it with --lines):
deleting an assertion from the test that runs always "survives".

Safe by construction: the repository is only read (git show / git archive); every experiment runs in a copy under a
folder this run makes (--workdir, else a new temporary folder) which is removed by that exact path at the end; a test
run that takes longer than --timeout has its own process group killed, and nothing else is signalled. SIGTERM and
SIGHUP (a caller's time limit, a closed terminal) end the run the same way as Ctrl-C: the group of the test run that is
going is killed, the folder this run made is removed, and the exit code is 128 plus the signal number (143, 129; Ctrl-C
is 130). A second signal during that clean-up is ignored. A signal the caller already ignores
(SIGHUP under nohup) stays ignored."""
import argparse
import ast
import collections
import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from swarm import round_testdiff  # noqa: E402

DEFAULT_CMD = "python3 -m unittest {modules}"
VERIFIED, CONTRADICTED, UNVERIFIABLE = "verified", "contradicted", "unverifiable"
DOC_SUFFIXES = (".md", ".rst", ".txt")
FLIPS = {"==": "!=", "!=": "==", "<": ">=", ">=": "<", ">": "<=", "<=": ">", "is not": "is", "is": "is not",
         "not in": "in", "in": "not in"}
OPERATOR = re.compile(rb"==|!=|<=|>=|<|>|\bis\s+not\b|\bnot\s+in\b|\bis\b|\bin\b")
FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)


class Interrupted(KeyboardInterrupt):
    """A SIGTERM or SIGHUP, turned into the exception Ctrl-C raises, so that the one clean-up path serves all three."""

    def __init__(self, signum):
        super().__init__(signum)
        self.signum = signum


class Failure(Exception):
    pass


def git(repo, *args, check=True):
    p = subprocess.run(["git", "-C", repo] + list(args), capture_output=True)
    if check and p.returncode:
        raise Failure("git %s: %s" % (" ".join(args[:2]), p.stderr.decode("utf-8", "replace").strip()))
    return p.stdout if p.returncode == 0 else None


def is_test(path):
    parts = path.split("/")
    base = parts[-1]
    return "tests" in parts[:-1] or "test" in parts[:-1] or base.startswith("test_") or base.endswith("_test.py")


def is_doc(path):
    return path.endswith(DOC_SUFFIXES) or path.split("/")[0] == "docs"


def commits(repo, rng):
    out = git(repo, "log", "--no-merges", "--reverse", "--format=%H %P|%s", rng).decode("utf-8", "replace")
    found = []
    for line in out.splitlines():
        head, _, subject = line.partition("|")
        shas = head.split()
        found.append({"sha": shas[0], "parent": shas[1] if len(shas) > 1 else None, "subject": subject})
    return found


def changes(repo, c):
    """{path: status} of one commit, without rename detection (a rename is a delete and an add)."""
    out = git(repo, "diff-tree", "--root", "--no-commit-id", "--name-status", "-r", "--no-renames", "-z", c["sha"])
    items = out.decode("utf-8", "surrogateescape").split("\0")
    result = {}
    for i in range(0, len(items) - 1, 2):
        result[items[i + 1]] = items[i][0]
    return result


def extract(repo, sha, dest):
    data = git(repo, "archive", "--format=tar", sha)
    with tarfile.open(fileobj=io.BytesIO(data)) as tf:
        for m in tf.getmembers():
            if os.path.isabs(m.name) or ".." in m.name.split("/"):
                raise Failure("archive member outside the copy: %s" % m.name)
        tf.extractall(dest, filter="tar") if sys.version_info >= (3, 12) else tf.extractall(dest)


def module_of(path):
    return path[:-3].replace("/", ".") if path.endswith(".py") else path


def build_command(template, tests):
    named = [t for t in tests if os.path.basename(t).startswith("test_")] or tests
    mods = " ".join(module_of(t) for t in named if t.endswith(".py"))
    paths = " ".join(shlex.quote(t) for t in named)
    return shlex.split(template.replace("{modules}", mods).replace("{tests}", paths))


def run(argv, cwd, timeout, tmp):
    """(exit code or None for a timeout, the output); the process group made here is the only one killed.

    The output goes to a file, not a pipe: a descendant that left the group (setsid, a daemon) and keeps the pipe
    open would make a read wait for it long after the timeout. The group is killed on any way out, a Ctrl-C included."""
    env = dict({k: v for k, v in os.environ.items() if not k.startswith("PAI_")}, PYTHONDONTWRITEBYTECODE="1",
               TMPDIR=tmp)
    with tempfile.TemporaryFile() as sink:
        p = subprocess.Popen(argv, cwd=cwd, env=env, stdout=sink, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            rc = p.wait(timeout=timeout)
        except BaseException as e:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()
            if not isinstance(e, subprocess.TimeoutExpired):
                raise
            rc = None
        sink.seek(0)
        out = sink.read().decode("utf-8", "replace")
    return rc, out


# ---- mutations -----------------------------------------------------------------------------------------------------

def offsets(src):
    starts, at = [0], 0
    for line in src.split(b"\n"):
        at += len(line) + 1
        starts.append(at)
    return starts


def mutations(source):
    """[(line, operator, what, start, end, replacement)] over the bytes of a Python source, in source order."""
    src = source.encode("utf-8")
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    starts = offsets(src)

    def at(line, col):
        return starts[line - 1] + col

    out = []

    def add(node, op, what, start, end, repl):
        out.append((node.lineno, op, what, start, end, repl))

    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            add(node, "delete-call", "statement replaced by pass", at(node.lineno, node.col_offset),
                at(node.end_lineno, node.end_col_offset), b"pass")
        elif isinstance(node, ast.Compare) and len(node.ops) == 1:
            left_end = at(node.left.end_lineno, node.left.end_col_offset)
            right_start = at(node.comparators[0].lineno, node.comparators[0].col_offset)
            m = OPERATOR.search(src[left_end:right_start])
            if m:
                old = re.sub(rb"\s+", b" ", m.group(0)).decode()
                add(node, "flip-compare", "`%s` became `%s`" % (old, FLIPS[old]), left_end + m.start(),
                    left_end + m.end(), FLIPS[old].encode())
        elif isinstance(node, ast.Constant):
            if isinstance(node.value, bool):
                add(node, "swap-bool", "%s became %s" % (node.value, not node.value), at(node.lineno, node.col_offset),
                    at(node.end_lineno, node.end_col_offset), str(not node.value).encode())
            elif isinstance(node.value, int):
                add(node, "change-constant", "%d became %d" % (node.value, node.value + 1),
                    at(node.lineno, node.col_offset), at(node.end_lineno, node.end_col_offset),
                    str(node.value + 1).encode())
        elif isinstance(node, FUNCS):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and \
                    isinstance(body[0].value.value, str):
                body = body[1:]
            if not body or any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in ast.walk(node)):
                continue
            first = body[0]
            line_start = starts[first.lineno - 1]
            text = src[line_start:at(first.lineno, first.col_offset)]
            if text.strip() or (len(body) == 1 and isinstance(first, ast.Pass)):
                continue
            add(first, "early-return", "`%s` returns at its first line" % node.name, line_start, line_start,
                text + b"return None\n")
    out.sort(key=lambda m: (m[0], m[3]))
    return out


def sample(items, limit):
    if limit <= 0 or len(items) <= limit:
        return items
    return [items[i * len(items) // limit] for i in range(limit)]


def inside(root, path):
    """True when root/path is a regular file that really lies inside root (no absolute path, no .., no link out)."""
    full = os.path.join(root, path)
    return not os.path.isabs(path) and ".." not in path.split("/") and os.path.isfile(full) and \
        not os.path.islink(full) and os.path.realpath(full).startswith(os.path.realpath(root) + os.sep)


def mutate_file(path, source, argv, cwd, timeout, tmp, limit, lines=None):
    """Run the tests on mutants of cwd/path; [{line, operator, what, line_text, outcome}] with outcome killed |
    survived | timeout (counted as killed)."""
    src = source.encode("utf-8")
    full = os.path.join(cwd, path)
    results = []
    seen = set()
    candidates = []
    for line, op, what, start, end, repl in mutations(source):
        if lines and not lines[0] <= line <= lines[1]:
            continue
        changed = src[:start] + repl + src[end:]
        if changed == src or changed in seen:
            continue
        try:
            compile(changed, path, "exec")
        except (SyntaxError, ValueError):
            continue
        seen.add(changed)
        candidates.append((line, op, what, changed))
    source_lines = source.splitlines()
    try:
        for line, op, what, changed in sample(candidates, limit):
            with open(full, "wb") as f:
                f.write(changed)
            rc, _ = run(argv, cwd, timeout, tmp)
            results.append({"file": path, "line": line, "operator": op, "what": what,
                            "line_text": source_lines[line - 1].strip()[:100] if line <= len(source_lines) else "",
                            "outcome": "timeout" if rc is None else ("survived" if rc == 0 else "killed")})
    finally:
        with open(full, "wb") as f:
            f.write(src)
    return results


# ---- static checks on a test file ----------------------------------------------------------------------------------

def _constantish(node, modules):
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return all(_constantish(e, modules) for e in node.elts)
    if isinstance(node, ast.Attribute):
        base = node
        while isinstance(base, ast.Attribute):
            base = base.value
        return isinstance(base, ast.Name) and base.id in modules and node.attr.isupper()
    return isinstance(node, ast.Name) and node.id in modules


def constant_assertions(source, old_source=""):
    """[(line, text)] of assertions added by a change whose every argument is a literal or a constant of an imported
    module: nothing the code under test does can change their result."""
    def scan(src):
        try:
            tree = ast.parse(src)
        except (SyntaxError, ValueError):
            return []
        modules = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                modules.update((a.asname or a.name).split(".")[0] for a in n.names)
            elif isinstance(n, ast.ImportFrom):
                modules.update(a.asname or a.name for a in n.names if a.name[:1].islower())
        found = []
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr.startswith("assert") \
                    and n.args and all(_constantish(a, modules) for a in n.args) and \
                    any(isinstance(a, (ast.Attribute, ast.Name)) or isinstance(a, ast.Constant) and
                        isinstance(a.value, str) for a in n.args):
                found.append((n.lineno, ast.unparse(n)[:100]))
        return found

    before = collections.Counter(t for _, t in scan(old_source)) if old_source else collections.Counter()
    out = []
    for line, text in scan(source):
        if before[text] > 0:
            before[text] -= 1
        else:
            out.append((line, text))
    return out


def static_findings(repo, c, tests):
    """Contradictions found by reading the changed test files: round_testdiff rejections and constant assertions."""
    found = []
    for path in tests:
        if not path.endswith(".py"):
            continue
        new = git(repo, "show", "%s:%s" % (c["sha"], path), check=False)
        if new is None:
            continue
        old = git(repo, "show", "%s:%s" % (c["parent"], path), check=False) if c["parent"] else None
        new_s = new.decode("utf-8", "replace")
        old_s = old.decode("utf-8", "replace") if old is not None else ""
        a = round_testdiff.facts(old_s) if old is not None else None
        b = round_testdiff.facts(new_s)
        if b is not None and (old is None or a is not None):
            for level, code, test, why, _ in round_testdiff.compare(a, b):
                if level == round_testdiff.REJECT:
                    found.append("%s %s: %s (%s)" % (path, test or "-", why, code))
        for line, text in constant_assertions(new_s, old_s):
            found.append("%s:%d: %s compares only constants, so no code under test can make it fail "
                         "(constant-assertion)" % (path, line, text))
    return found


# ---- which tests a commit added or changed, and how they ended ---------------------------------------------------

def test_dumps(source):
    """{qualified test name: dump of its code} of a Python test file (Class.test_x, or test_x at module level)."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return {}
    found = {}

    def visit(node, prefix):
        for n in node.body:
            if isinstance(n, ast.ClassDef):
                visit(n, prefix + n.name + ".")
            elif isinstance(n, FUNCS) and n.name.startswith("test"):
                found[prefix + n.name] = ast.dump(n)
    visit(tree, "")
    return found


def touched_tests(repo, c, tests):
    """[(file, qualified name)] of the tests a commit added or changed."""
    out = []
    for path in tests:
        if not path.endswith(".py"):
            continue
        new = git(repo, "show", "%s:%s" % (c["sha"], path), check=False)
        old = git(repo, "show", "%s:%s" % (c["parent"], path), check=False)
        before = test_dumps(old.decode("utf-8", "replace")) if old is not None else {}
        for name, dump in test_dumps(new.decode("utf-8", "replace") if new is not None else "").items():
            if before.get(name) != dump:
                out.append((path, name))
    return out


HEADER = re.compile(r"^(test\w*) \(([\w.]+)\)", re.M)
RESULT = re.compile(r"(?:^|\.\.\. )(ok|FAIL|ERROR|skipped\b.*|expected failure|unexpected success)$")


def outcomes(output):
    """{dotted test id: ok | FAIL | ERROR | ...} read from `unittest -v` output. A test that writes to stderr puts its
    result on a later line, so the result is the last result-looking line before the next test's header."""
    heads = list(HEADER.finditer(output))
    found = {}
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(output)
        results = [RESULT.search(l) for l in output[m.end():end].splitlines()]
        results = [r.group(1) for r in results if r]
        if results:
            found[m.group(2)] = "skipped" if results[-1].startswith("skipped") else results[-1]
    return found


def passing(touched, results):
    """The touched tests (file, name) that the verbose output says passed."""
    green = []
    for path, name in touched:
        for dotted, outcome in results.items():
            if outcome == "ok" and (dotted == module_of(path) + "." + name or dotted.endswith("." + name)
                                    and dotted.startswith(module_of(path))):
                green.append(name)
                break
    return green


# ---- one commit ----------------------------------------------------------------------------------------------------

def check_commit(repo, c, opts, work):
    files = changes(repo, c)
    tests = sorted(p for p in files if is_test(p) and not is_doc(p))
    product = sorted(p for p in files if not is_test(p) and not is_doc(p))
    res = {"commit": c["sha"][:7], "subject": c["subject"], "kind": "", "verdict": UNVERIFIABLE, "details": [],
           "mutants": []}
    if not tests and not product:
        res["kind"] = "docs"
        res["details"].append("only documentation changed; there is no claim about tests to check")
        return res
    contradictions, verified, notes = [], [], res["details"]
    if opts["static"] and tests:
        contradictions += static_findings(repo, c, tests)
    if not tests:
        res["kind"] = "product-only"
        notes.append("changes product files and no test: %s" % ", ".join(product[:4]))
    elif not c["parent"]:
        res["kind"] = "root"
        notes.append("a root commit has no parent to compare with")
    else:
        res["kind"] = "fix" if product else "tests-only"
        copy = os.path.join(work, "c%s" % c["sha"][:10])
        tmp = os.path.join(work, "tmp-%s" % c["sha"][:10])
        os.makedirs(tmp)
        try:
            extract(repo, c["sha"], copy)
            argv = build_command(opts["test_cmd"], tests)
            if "unittest" in argv and "-v" not in argv:
                argv.append("-v")  # the per-test outcomes of the fix experiment are read from it
            rc, tail = run(argv, copy, opts["timeout"], tmp)
            if rc != 0:
                notes.append("the commit's own tests do not pass in the copy (%s): %s" % (
                    "timeout" if rc is None else "exit %d" % rc, " ".join(argv)))
                last = tail.strip().splitlines()[-1:]
                if last:
                    notes.append("last line: " + last[0][:160])
            elif product:
                new = []  # the product files the parent does not have
                for p in product:
                    parent = git(repo, "show", "%s:%s" % (c["parent"], p), check=False)
                    target = os.path.join(copy, p)
                    if parent is None:
                        new.append(p)
                        if os.path.exists(target):
                            os.remove(target)
                    else:
                        os.makedirs(os.path.dirname(target), exist_ok=True)
                        with open(target, "wb") as f:
                            f.write(parent)
                rc2, tail2 = run(argv, copy, opts["timeout"], tmp)
                names = ", ".join(product[:4]) + (" ..." if len(product) > 4 else "")
                if rc2 == 0:
                    contradictions.append("with %s put back to the parent's version the tests still pass: they do "
                                          "not guard this change" % names)
                elif rc2 is None:
                    notes.append("with %s put back the tests timed out (%ss)" % (names, opts["timeout"]))
                else:
                    kind = import_error_note(tail2[-600:], new)
                    verified.append("with %s put back to the parent's version the tests fail (exit %d)%s" % (
                        names, rc2, kind))
                    touched = touched_tests(repo, c, tests)
                    green = passing(touched, outcomes(tail2))
                    if green:
                        contradictions.append("%d of %d tests this commit added or changed still pass with the "
                                              "product files put back: %s" % (len(green), len(touched),
                                                                              ", ".join(green[:6])))
            else:
                targets = [m for m in opts["mutate"] if m in files or os.path.lexists(os.path.join(copy, m)) or
                           os.path.isabs(m) or ".." in m.split("/")]
                if not opts["mutate"]:
                    notes.append("a tests-only commit: name the Python files under test with --mutate to look for "
                                 "surviving mutants")
                for m in targets:
                    path = os.path.join(copy, m)
                    if not inside(copy, m):
                        notes.append("--mutate %s is not a file of the commit's tree; it was skipped" % m)
                        continue
                    with open(path, encoding="utf-8", errors="replace") as f:
                        source = f.read()
                    res["mutants"] += mutate_file(m, source, argv, copy, opts["timeout"], tmp, opts["max_mutants"],
                                                  opts["lines"])
                done = [x for x in res["mutants"]]
                survived = [x for x in done if x["outcome"] == "survived"]
                if opts["mutate"] and not done:
                    notes.append("no mutation could be made in %s" % ", ".join(opts["mutate"]))
                elif done:
                    msg = "%d mutants: %d killed, %d survived" % (len(done), len(done) - len(survived), len(survived))
                    if survived:
                        contradictions.append(msg + " (some may be equivalent mutations)")
                    else:
                        verified.append(msg)
        finally:
            shutil.rmtree(copy, ignore_errors=True)
            shutil.rmtree(tmp, ignore_errors=True)
    if contradictions:
        res["verdict"] = CONTRADICTED
    elif verified:
        res["verdict"] = VERIFIED
    res["details"] = verified + contradictions + [n for n in notes]
    res["contradictions"] = contradictions
    return res


def import_error_note(tail, new):
    """What the output TAIL of the tests run with the product files put back says about an import error, as a note
    to append ('' when there is none). NEW: the product files the parent does not have. unittest's loader prints
    "ImportError: Failed to import test module" for every kind, so the kind is read from the error under it: a module
    that is missing is called a new product file only when it is one of NEW (pkg.mod: pkg/mod.py or
    pkg/mod/__init__.py), also when it is imported as a name (`from pkg import mod` says "cannot import name 'mod'
    from 'pkg'"); a name that cannot be imported from a module that is there is said to be just that."""
    def is_new(dotted):
        stem = dotted.replace(".", "/")
        files = (stem + ".py", stem + "/__init__.py")
        return any(p in files or p.endswith(tuple("/" + f for f in files)) for p in new)

    m = re.search(r"ModuleNotFoundError: No module named '([\w.]+)'", tail)
    if m:
        if is_new(m.group(1)):
            return " (an import error: the product file is new in this commit)"
        return " (an import error: no module named '%s')" % m.group(1)
    m = re.search(r"cannot import name '(\w+)'(?: from '([\w.]+)')?", tail)
    if m:
        if m.group(2) and is_new(m.group(2) + "." + m.group(1)):
            return " (an import error: the product file is new in this commit)"
        return " (an import error: cannot import name '%s'%s: the name is not in the parent's version)" % (
            m.group(1), " from " + m.group(2) if m.group(2) else "")
    if re.search(r"ImportError|ModuleNotFoundError", tail):
        return " (an import error)"
    return ""


def run_range(repo, rng, opts):
    work = opts.get("workdir")
    made = None
    if work:
        os.makedirs(work, exist_ok=True)
        work = made = tempfile.mkdtemp(prefix="claim-check-", dir=work)
    else:
        work = made = tempfile.mkdtemp(prefix="claim-check-")
    try:
        return [check_commit(repo, c, opts, work) for c in commits(repo, rng)]
    finally:
        shutil.rmtree(made, ignore_errors=True)


def render(results, rng):
    lines = ["claim_check: %s (%d commits)" % (rng, len(results))]
    for verdict in (VERIFIED, CONTRADICTED, UNVERIFIABLE):
        group = [r for r in results if r["verdict"] == verdict]
        lines.append("")
        lines.append("%s (%d)" % (verdict, len(group)))
        for r in group:
            lines.append("  %s %s [%s]" % (r["commit"], r["subject"], r["kind"]))
            for d in r["details"]:
                lines.append("      %s" % d)
            for m in r["mutants"]:
                if m["outcome"] == "survived":
                    lines.append("      SURVIVED %s:%d %s: %s    | %s" % (m["file"], m["line"], m["operator"],
                                                                         m["what"], m["line_text"]))
    counts = collections.Counter(r["verdict"] for r in results)
    lines += ["", "summary: %d verified, %d contradicted, %d unverifiable" % (
        counts[VERIFIED], counts[CONTRADICTED], counts[UNVERIFIABLE])]
    return "\n".join(lines)


def _catch_signals():
    """Make SIGTERM and SIGHUP raise Interrupted once; the previous handlers are returned for putting back. Nothing is
    changed outside the main thread (signal handlers can only be set there)."""
    import threading
    if threading.current_thread() is not threading.main_thread():
        return {}
    # a signal the caller ignores stays ignored: `nohup claim_check ... &` must outlive its terminal (as it did before)
    signals = tuple(s for s in (signal.SIGTERM, signal.SIGHUP) if signal.getsignal(s) is not signal.SIG_IGN)

    def stop(signum, frame):
        for s in signals:  # one is enough: the clean-up that follows must not be cut short by the next
            signal.signal(s, signal.SIG_IGN)
        raise Interrupted(signum)
    return {s: signal.signal(s, stop) for s in signals}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="claim_check", description=__doc__.split("\n")[0])
    ap.add_argument("--repo", default=".")
    ap.add_argument("--range", required=True, dest="rng", help="a git revision range such as BASE..HEAD")
    ap.add_argument("--test-cmd", default=DEFAULT_CMD, help="run in the copy; {modules} and {tests} are filled in")
    ap.add_argument("--mutate", action="append", default=[], metavar="FILE",
                    help="a Python file (path in the repository) to mutate for tests-only commits; repeatable")
    ap.add_argument("--lines", metavar="FIRST-LAST", help="only mutate these lines of the --mutate files")
    ap.add_argument("--max-mutants", type=int, default=40, help="per file and commit, evenly spaced; 0 is all")
    ap.add_argument("--timeout", type=float, default=300, help="seconds per test run")
    ap.add_argument("--workdir", help="a folder to make the copies in (default: a new temporary folder)")
    ap.add_argument("--no-static", action="store_false", dest="static", help="skip the static checks of test files")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    lines = None
    if a.lines:
        m = re.fullmatch(r"(\d+)-(\d+)", a.lines)
        if not m:
            ap.error("--lines wants FIRST-LAST, e.g. 60-75")
        lines = (int(m.group(1)), int(m.group(2)))
    opts = {"lines": lines, "test_cmd": a.test_cmd, "mutate": a.mutate, "max_mutants": a.max_mutants, "timeout": a.timeout,
            "workdir": a.workdir, "static": a.static}
    old = _catch_signals()
    try:
        git(a.repo, "rev-parse", "--git-dir")
        results = run_range(a.repo, a.rng, opts)
    except (Failure, OSError) as e:
        print("claim_check: %s" % e, file=sys.stderr)
        return 2
    except KeyboardInterrupt as e:  # run() has killed the test run's group and run_range() removed its folder
        print("claim_check: interrupted%s; the copies were removed" % (
            " (%s)" % signal.Signals(e.signum).name if isinstance(e, Interrupted) else ""), file=sys.stderr)
        return 128 + (e.signum if isinstance(e, Interrupted) else signal.SIGINT)
    finally:
        for s, h in old.items():
            if h is not None:
                signal.signal(s, h)
    print(json.dumps(results, indent=1) if a.json else render(results, a.rng))
    return 1 if any(r["verdict"] == CONTRADICTED for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
