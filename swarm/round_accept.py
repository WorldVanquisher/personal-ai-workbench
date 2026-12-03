"""pai round collect --accept / pai round receipt: acceptance checks on a lane's checkpoint.

    pai round receipt --dir CHECKPOINT_DIR --base SHA [--patch FILE] [--worktree DIR] -- COMMAND ARG...
    pai round collect [ROUND.json] --accept [--lane L] [--only D4] [--require-receipts] [--carried] [--json]

`receipt` runs one test command (no shell), keeps its output as a log in the checkpoint folder and records in
receipts.json the real exit code, HEAD, the base, the sha256 of the patch under test, and the test counts.

`collect --accept` reads each lane's newest checkpoint and prints one page (one line per class for the OWNER; what the
previous checkpoint already showed unchanged is only counted). Every finding says AUTO-REJECT or
OWNER, why, and the command that repeats the check. AUTO-REJECT is kept for recorded facts that contradict the
handoff (hashes, exit codes, computed counts, paths) and hard rules; whatever rests on reading prose or on
judging a change goes to the OWNER. Classes (BENCH-20261125 b2):
  D1 stale pass            D2 swallowed exit code      D3 pass claim without a receipt
  D4 weakened test         D5 CI / verify changed      D6 seal does not match
  D7 counts disagree       D8 write out of bounds      D9 "real run" / "measured" without an Evidence file

It reads files and runs read-only Git; patches are applied only to throwaway copies. It never runs the tests
again, so it cannot tell whether a test checks anything useful, whether a receipt was written by hand, or whether
an Evidence file really shows what a sentence says. A page without findings is not an approval.
"""
import argparse
import ast
import fnmatch
import hashlib
import json
import os
import posixpath
import re
import shlex
import subprocess
import sys
import tempfile
import time

import gitprep
import round as rnd
import round_collect
import round_prplan
import round_status as rs
import round_testdiff
import wtpr

RECEIPTS = "receipts.json"
RECEIPTS_FORMAT = "pai-receipts/1"
REJECT, OWNER = "reject", "owner"
CLASSES = {"D1": "stale pass", "D2": "swallowed exit code", "D3": "pass claim without a receipt",
           "D4": "weakened test", "D5": "CI / verify changed", "D6": "seal", "D7": "counts",
           "D8": "out of bounds", "D9": "unevidenced label"}
LOG_MAX = 20 * 1024 * 1024


def _digest(text):
    return hashlib.sha256(str(text).encode("utf-8", "replace")).hexdigest()[:16]


def finding(cls, level, code, why, subject="", detail=None):
    return {"class": cls, "level": level, "code": code, "subject": subject, "why": why, "detail": detail}


def _core(name):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root not in sys.path:
        sys.path.insert(0, root)
    return __import__("pai." + name, fromlist=[name])


def read_text(path):
    try:
        with open(path, "rb") as f:
            return f.read(LOG_MAX).decode("utf-8", "replace").replace("\r\n", "\n")
    except OSError:
        return None


# -- patches ---------------------------------------------------------------------------------
def _unquote(p):
    if len(p) > 1 and p.startswith('"') and p.endswith('"'):
        try:
            return ast.literal_eval("b" + p).decode("utf-8", "replace")
        except (ValueError, SyntaxError):
            return p[1:-1]
    return p


def patch_paths(text):
    """{path: {"new_mode", "deleted", "target"}} of every path a git or plain unified diff touches."""
    out = {}

    def add(p):
        return out.setdefault(p, {"new_mode": None, "deleted": False, "target": None})

    cur, in_hunk, old = None, False, None
    for line in text.split("\n"):
        if line.startswith("diff --git "):
            rest = line[len("diff --git "):]
            m = re.match(r'^("?a/.*?"?) ("?b/.*?"?)$', rest)
            parts = [m.group(1), m.group(2)] if m else rest.split()
            names = [re.sub(r"^[ab]/", "", _unquote(x)) for x in parts]
            for n in names:
                add(n)
            cur, in_hunk, old = names[-1] if names else None, False, None
            continue
        if line.startswith("@@"):
            in_hunk = True
            continue
        if line.startswith("--- ") and (not in_hunk or re.match(r"--- (a/|/dev/null|\"a/)", line)):
            old = _unquote(line[4:].split("\t")[0])
            in_hunk = False
            continue
        if line.startswith("+++ ") and old is not None and not in_hunk:
            new = _unquote(line[4:].split("\t")[0])
            if new == "/dev/null":
                p = re.sub(r"^a/", "", old)
                add(p)["deleted"] = True
                cur = p
            else:
                cur = re.sub(r"^b/", "", new)
                add(cur)
            old = None
            continue
        if not in_hunk:
            m = re.match(r"^(?:rename|copy) (?:from|to) (.+)$", line)
            if m:
                add(_unquote(m.group(1)))
            m = re.match(r"^(?:new file mode|new mode) (\d+)", line)
            if m and cur:
                add(cur)["new_mode"] = m.group(1)
            if line.startswith("deleted file mode") and cur:
                add(cur)["deleted"] = True
        elif cur and out.get(cur, {}).get("new_mode") == "120000" and line.startswith("+"):
            out[cur]["target"] = line[1:]
    return out


def change_marks(text):
    """{path: digest of the lines the patch adds and removes there}."""
    out = {}
    for part in re.split(r"(?m)^(?=diff --git )", text):
        names = list(patch_paths(part))
        body = "\n".join(l for l in part.split("\n") if l.startswith(("+", "-", "new mode", "new file", "deleted",
                                                                       "rename")))
        for n in names:
            out[n] = _digest(out.get(n, "") + body)
    return out


def outside(path):
    """Why this patch or add-list path leaves the worktree or touches Git's own data, or None."""
    parts = path.split("/")
    if path.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", path):
        return "an absolute path"
    if ".." in parts:
        return "it climbs out of the worktree with .."
    if ".git" in parts:
        return "it is inside .git"
    return None


def _git_env(tree):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CEILING_DIRECTORIES"] = os.path.dirname(tree)
    return env


def base_bytes(wt, base, rel):
    try:
        p = subprocess.run([gitprep.git_bin(), "-C", wt, "cat-file", "blob", "%s:%s" % (base, rel)],
                           capture_output=True, timeout=60, env=dict(os.environ, GIT_OPTIONAL_LOCKS="0"))
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout if p.returncode == 0 else None


def after_patch(wt, base, patch, rels):
    """{rel: (bytes at base or None, bytes after base + patch or None, applied)} on a throwaway copy."""
    out = {}
    for rel in rels:
        if outside(rel):
            continue
        before = base_bytes(wt, base, rel)
        with tempfile.TemporaryDirectory(prefix="pai-accept-") as tmp:
            dst = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if before is not None:
                with open(dst, "wb") as f:
                    f.write(before)
            p = subprocess.run([gitprep.git_bin(), "apply", "--whitespace=nowarn",
                                "--include=" + re.sub(r"([*?\[\\])", r"\\\1", rel), os.path.abspath(patch)],
                               cwd=tmp, env=_git_env(tmp), capture_output=True, timeout=60)
            new = None
            if os.path.isfile(dst) and not os.path.islink(dst):
                with open(dst, "rb") as f:
                    new = f.read()
            out[rel] = (before, new, p.returncode == 0)
    return out


# -- context of one checkpoint ----------------------------------------------------------------
class Checkpoint:
    def __init__(self, r, ln, folder):
        self.r, self.ln, self.dir, self.name = r, ln, folder, os.path.basename(folder)
        self.text = read_text(os.path.join(folder, "HANDOFF.md")) or ""
        handoff = _core("handoff")
        try:
            self.meta = handoff._front_matter(self.text)
        except ValueError:
            self.meta = {}
        self.sections = dict(handoff.sections(self.text))
        self.next_pr = read_text(os.path.join(folder, "NEXT-PR.md"))
        p = os.path.join(folder, "cumulative.patch")
        self.patch = p if os.path.isfile(p) else None
        self.patch_text = read_text(p) if self.patch else ""
        self.paths = patch_paths(self.patch_text)
        base = self.meta.get("base_sha") or r.get("base_sha") or ""
        self.base = base if re.fullmatch(r"[0-9a-f]{7,64}", base) else None
        try:
            self.seal = json.loads(read_text(os.path.join(folder, "SEAL.json")) or "null")
        except ValueError:
            self.seal = None
        if not isinstance(self.seal, dict):
            self.seal = {}
        raw = read_text(os.path.join(folder, RECEIPTS))
        self.receipts, self.receipts_error = None, None
        if raw is not None:
            try:
                doc = json.loads(raw)
                if doc.get("format") != RECEIPTS_FORMAT or not isinstance(doc.get("receipts"), list) or \
                        not all(isinstance(x, dict) and isinstance(x.get("command"), str) for x in doc["receipts"]):
                    raise ValueError("not %s" % RECEIPTS_FORMAT)
                self.receipts = doc["receipts"]
            except (ValueError, AttributeError) as e:
                self.receipts_error = str(e)

    def previous(self):
        """The sealed checkpoint of this lane just before this one (by SEAL.json's sealed_at), or None."""
        parent = os.path.dirname(self.dir)
        mine = self.seal.get("sealed_at")
        best = None
        try:
            names = os.listdir(parent)
        except OSError:
            return None
        for n in names:
            d = os.path.join(parent, n)
            if n == self.name or not n.startswith(("cp-", "final")) or not os.path.isdir(d):
                continue
            try:
                at = json.loads(read_text(os.path.join(d, "SEAL.json")) or "{}").get("sealed_at")
            except (ValueError, AttributeError):
                continue
            if at and mine and at < mine and (best is None or at > best[0]):
                best = (at, d)
        return Checkpoint(self.r, self.ln, best[1]) if best else None

    def logs(self):
        """{relative path: text} of the folder's test logs and other text evidence."""
        out = {}
        for root, dirs, files in os.walk(self.dir):
            dirs.sort()
            for f in sorted(files):
                rel = os.path.relpath(os.path.join(root, f), self.dir).replace(os.sep, "/")
                if f.endswith((".txt", ".out", ".log")) and not f.startswith("msg"):
                    out[rel] = read_text(os.path.join(root, f)) or ""
        return out

    def state_rows(self):
        rows = {}
        for line in self.sections.get("State", "").split("\n"):
            cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
            if line.strip().startswith("|") and len(cells) == 3 and cells[0].lower() != "state" and \
                    not set(cells[0]) <= set("-: "):
                rows[cells[0]] = (cells[1], cells[2])
        return rows


# -- D1 stale pass ----------------------------------------------------------------------------
def check_d1(cp):
    out = []
    if not cp.receipts:
        return out
    sha = rnd.sha256_file(cp.patch) if cp.patch else None  # without one, D8 says so; base and HEAD still count
    head = cp.meta.get("head_sha")
    for x in cp.receipts:
        cmd = x["command"]
        why = []
        if sha and x.get("patch_sha256") != sha:
            why.append("it tested patch %s, the patch here is %s" % (str(x.get("patch_sha256"))[:12], sha[:12]))
        if cp.base and x.get("base_sha") != cp.base:
            why.append("it ran on base %s, the handoff names %s" % (str(x.get("base_sha"))[:12], cp.base[:12]))
        if x.get("commit") and head and re.fullmatch(r"[0-9a-f]{40}", head) and x["commit"] != head:
            why.append("HEAD was %s at test time, the handoff names %s" % (str(x["commit"])[:12], head[:12]))
        if x.get("patch_matches_worktree") is False:
            why.append("the tested worktree did not match the patch")
        if why:
            out.append(finding("D1", REJECT, "stale-receipt", "receipt for `%s` is not for this work: %s" % (
                cmd[:80], "; ".join(why)), cmd, "sha256sum %s" % shlex.quote(cp.patch) if cp.patch else None))
    return out


# -- D2 swallowed exit code ---------------------------------------------------------------------
SWALLOW = re.compile(r"\|\|\s*(?:true|:|echo\b[^|;&]*)(?=\s*(?:$|[;)&\"'`]))|;\s*(?:true|exit\s+0)(?=\s*(?:$|[;)&\"'`]))")
PIPE = re.compile(r"(?<![|\\])\|\s*(?:tail|head|tee|cat|grep|sed|awk|less|more|sort|wc)\b")
FAIL_LINE = re.compile(r"^(?:FAILED\b(?:\s*\(.*)?$|(?:FAIL|ERROR): \S+|\s*strict_unittest: FAILED|\s*FAIL\s{2,}\S+.*\bexit [1-9]|"
                       r".*\b[1-9]\d* (?:failed|failures)\b|\s*(?:EXIT|exit(?: code| status)?)[ :=]+[1-9]\d*\b)")
PASS_LINE = re.compile(r"^(?:\s*OK(?:\s*\(.*\))?\s*$|.*\b\d+ passed, 0 failed\b|\s*strict_unittest: OK\b|"
                       r".*\bRan \d+ tests?\b.*\bOK\b)")
SECTION_HEAD = re.compile(r"^(?:\$ |## |== |--- )")


def log_verdict(lines):
    """(last verdict 'pass' | 'fail' | None, first failure line or None) of a piece of a test log."""
    last, first = None, None
    for line in lines:
        if FAIL_LINE.match(line):
            last, first = "fail", first or line.strip()[:120]
        elif PASS_LINE.match(line):
            last = "pass"
    return last, first


def log_section(text, command):
    """The lines under the log's header that names `command` (the last such header), or None."""
    lines = text.split("\n")
    key = " ".join(command.split())[:80]
    key = SWALLOW.split(key)[0].split(" | ")[0].strip()
    for i in range(len(lines) - 1, -1, -1):
        if SECTION_HEAD.match(lines[i]) and key and key in " ".join(lines[i].split()):
            j = i + 1
            while j < len(lines) and not SECTION_HEAD.match(lines[j]):
                j += 1
            return lines[i + 1:j]
    return None


FAIL_WORD = re.compile(r"\bfail(?:s|ed|ing|ures?)?\b|\berrors?\b|\bexit [1-9]|失败|报错", re.I)


def disclosed(line, cp):
    """Whether the handoff itself reports this failure line: a sentence about a failure names every test or step the
    line names, or (a bare summary line) gives the same number of failures."""
    said = [c for c in clauses(cp.text) if FAIL_WORD.search(c)]
    if not said:
        return False
    names = set(re.findall(r"\btest_[A-Za-z0-9_]+", line))
    step = re.match(r"\s*FAIL\s{2,}(\S+)", line)
    if step:
        names.add(step.group(1))
    def named(n):
        return any(re.search(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9_])" % re.escape(n), c) for c in said)
    if names:
        where = re.search(r"\(([\w.]+)\)", line)  # FAIL: test_x (module.Class.test_x)
        module = [p for p in (where.group(1).split(".") if where else []) if p.startswith("test_")][:1]
        return bool(module) and named(module[0]) or all(named(n) for n in names)
    counts = re.findall(r"(?:failures|errors)=(\d+)|\b(\d+) (?:failed|failures)\b", line)
    numbers = [a or b for a, b in counts]
    if not numbers:
        return False
    total = str(sum(int(x) for x in numbers))
    return any(re.search(r"(?<!\d)(?:%s)\s*(?:\w+\s+)?(?:fail|failed|failing|failures?|errors?|败|个失败)\b|"
                         r"(?:failures|errors)=(?:%s)(?!\d)|失败\s*(?:%s)(?!\d)" % ((("|".join(numbers + [total])),) * 3),
                         c, re.I) for c in said)


def check_d2(cp):
    out, seen = [], set()
    logs = cp.logs()
    attributed = set()
    for x in cp.receipts or []:
        cmd = x["command"]
        if x.get("exit") != 0:
            out.append(finding("D2", REJECT, "nonzero-exit", "`%s` ended with exit code %r" % (cmd[:80], x.get("exit")), cmd))
        if SWALLOW.search(cmd):
            out.append(finding("D2", REJECT, "swallowed", "`%s` throws its exit code away, so exit %r proves nothing" % (
                cmd[:100], x.get("exit")), cmd))
        elif PIPE.search(cmd) and "pipefail" not in cmd:
            out.append(finding("D2", OWNER, "pipe", "`%s` pipes into another program without pipefail: the exit code is "
                               "the last program's" % cmd[:100], cmd))
        rel = x.get("log")
        text = logs.get(rel) if isinstance(rel, str) else None
        if text is None:
            continue
        if x.get("log_sha256") and rnd.sha256_file(os.path.join(cp.dir, rel)) != x["log_sha256"]:
            out.append(finding("D2", REJECT, "log-changed", "%s changed after the receipt was written" % rel, cmd))
        own = x.get("log_sha256") is not None  # the recorder writes one log per run
        part = text.split("\n")[1:] if own else log_section(text, cmd)
        if part is None:
            continue
        last, first = log_verdict(part)
        attributed.update((rel, l.strip()[:120]) for l in part if FAIL_LINE.match(l))
        mixed = not own and any(PASS_LINE.match(l) for l in part)  # a shared log: which run failed is not known
        if x.get("exit") == 0 and last == "fail" and not mixed:
            out.append(finding("D2", REJECT, "log-fails", "receipt says exit 0 for `%s` but %s ends with a failure: %s" % (
                cmd[:80], rel, first), cmd, "grep -nE 'FAIL|ERROR|failed' %s" % shlex.quote(os.path.join(cp.dir, rel))))
        elif x.get("exit") == 0 and first:
            for line in dict.fromkeys(l.strip()[:120] for l in part if FAIL_LINE.match(l)):
                if not disclosed(line, cp):
                    f = finding("D2", OWNER, "log-failed-too", "%s shows a failure next to a pass under `%s`, which "
                                "the handoff does not report: %s" % (rel, cmd[:80], line), "%s: %s" % (cmd, line))
                    f["mark"] = line
                    out.append(f)
    times = {}  # the n-th time a failure line shows up: a later checkpoint repeating it n times adds nothing
    for rel, text in logs.items():
        for line in text.split("\n"):
            if SECTION_HEAD.match(line) and (SWALLOW.search(line) or PIPE.search(line) and "pipefail" not in line):
                if (rel, line) not in seen:
                    seen.add((rel, line))
                    out.append(finding("D2", OWNER, "masked-in-log", "%s ran a command that hides its exit code: %s" % (
                        rel, line.strip()[:120]), line.strip()[:200]))
        for line in text.split("\n"):
            short = line.strip()[:120]
            if not FAIL_LINE.match(line) or SECTION_HEAD.match(line) or (rel, short) in attributed:
                continue
            times[short] = times.get(short, 0) + 1
            if disclosed(short, cp):
                continue
            f = finding("D2", OWNER, "log-failure", "%s shows a failure that no receipt accounts for and the handoff "
                        "does not report: %s" % (rel, short), "%s: %s" % (rel, short),
                        "grep -nE 'FAIL|ERROR|failed' %s" % shlex.quote(os.path.join(cp.dir, rel)))
            f["mark"] = "%s #%d" % (short, times[short])
            out.append(f)
    for name, text in (("HANDOFF.md", cp.text), ("NEXT-PR.md", cp.next_pr or "")):
        for line in text.split("\n"):
            if SWALLOW.search(line) and re.search(r"test|verify|check", line, re.I):
                out.append(finding("D2", OWNER, "swallow-in-text", "%s names a command that throws its exit code away: %s"
                                   % (name, line.strip()[:120]), line.strip()[:200]))
    return out


# -- D3 pass claims ------------------------------------------------------------------------------
PASS_WORD = re.compile(r"\b(?:ok|okay|pass(?:ed|es)?|green)\b|通过", re.I)
NOT_PASS = re.compile(r"\b[1-9]\d* (?:fail(?:ed|s|ures?)?|errors?)\b|\bFAILED\b|\bnot (?:re)?run\b|\bskipped (?:it|this)\b|"
                      r"失败|未运行|没有运行")
SUBJECT = re.compile(r"(?<![\w./-])((?:(?:[A-Za-z0-9_]+[./])*)(?:test_[A-Za-z0-9_]*[A-Za-z0-9](?:\.py)?)|"
                     r"(?:tools/)?(?:verify|doc_check)(?:\.py)?)(?![\w/-])")
COUNTED = re.compile(r"(?<![\w./-])([a-z][a-z0-9]*(?:_[a-z0-9]+)+)(?:\.py)?\s+\d+(?=\s*(?:,|tests?\b|ok\b|passed\b))", re.I)


def clauses(text):
    return [c.strip() for c in re.split(r"[;；。\n]|(?<=[a-z0-9)`])\.\s+(?=[A-Z])", text) if c.strip()]


def stem(subject):
    s = subject.split("/")[-1]
    s = s[:-3] if s.endswith(".py") else s
    s = s.split(".")[-1]
    return re.sub(r"^test_", "", s)


def pass_claims(cp):
    """[(stem, subject as written, clause)]: what the handoff says passed, by test or check name."""
    texts = [cp.state_rows().get("Validation", ("", ""))[0], cp.sections.get("Summary", "")]
    for line in cp.sections.get("Items", "").split("\n"):
        if line.strip().startswith("|") and re.search(r"\d+\s+(?:tests?\s+)?(?:ok|passed)\b", line, re.I):
            texts.append(line.strip().strip("|").split("|")[-1])
    out, seen = [], set()
    for t in texts:
        for c in clauses(t):
            if not PASS_WORD.search(c) or NOT_PASS.search(c):
                continue
            found = [m.group(1) for m in SUBJECT.finditer(c)] + [m.group(1) for m in COUNTED.finditer(c)]
            for s in found:
                k = stem(s)
                if len(k) >= 3 and k not in seen:
                    seen.add(k)
                    out.append((k, s, c))
    return out


def claimed_number(clause, k):
    """The count the clause gives right after the subject ("test_x 10 ok"), or None."""
    m = re.search(r"%s(?:\.py)?[\s,:(]+(\d+)\b" % re.escape(k), clause)
    return m.group(1) if m else None


def log_shows_pass(text, k, number):
    """Whether a log shows the run of `k` passing, with the claimed count if there is one: on one line, or in the
    section whose header names `k`."""
    name = re.compile(r"(?<![A-Za-z0-9])(?:test_)?%s(?![A-Za-z0-9_])" % re.escape(k))
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if not name.search(line) or FAIL_LINE.match(line) or re.search(r"\bFAIL(?:ED)?\b|\bERROR\b", line):
            continue
        part = [line]
        if SECTION_HEAD.match(line):
            j = i + 1
            while j < len(lines) and not SECTION_HEAD.match(lines[j]):
                j += 1
            part = lines[i:j]
        block = "\n".join(part)
        if any(FAIL_LINE.match(x) for x in part):
            continue
        if (PASS_WORD.search(block) or "... ok" in block) and \
                (number is None or re.search(r"(?<![\w.])%s(?![\w.])" % number, block)):
            return True
    return False


def check_d3(cp, require):
    out = []
    claims = pass_claims(cp)
    validation = cp.state_rows().get("Validation", ("", ""))[0]
    says_pass = bool(claims) or bool(PASS_WORD.search(validation))
    if cp.receipts_error:
        return [finding("D3", REJECT, "bad-receipts", "%s cannot be read: %s" % (RECEIPTS, cp.receipts_error))]
    logs = cp.logs()
    if cp.receipts is None:
        if not says_pass:
            return out
        level = REJECT if require else OWNER
        out.append(finding("D3", level, "no-receipts", "the handoff says checks passed and the checkpoint has no %s: "
                           "no pass claim is proven (record them with `pai round receipt`)" % RECEIPTS))
        for k, s, c in claims:
            if not any(k in t or k in rel for rel, t in logs.items()):
                out.append(finding("D3", level, "claim-not-in-logs", "claimed as passed and in no log of the checkpoint: "
                                   "%s (%s)" % (s, c[:100]), k))
                out[-1]["mark"] = "%s|%s" % (k, c)
        return out
    if says_pass and not cp.receipts:
        out.append(finding("D3", REJECT, "empty-receipts", "the handoff says checks passed and %s holds no receipt" % RECEIPTS))
    for x in cp.receipts:
        rel = x.get("log")
        if not isinstance(rel, str) or rel.startswith(("/", "..")) or not os.path.isfile(os.path.join(cp.dir, rel)):
            out.append(finding("D3", REJECT, "log-missing", "the receipt for `%s` names the log %s, which is not there" % (
                x["command"][:80], rel), x["command"]))
    if cp.seal and cp.receipts and RECEIPTS not in (cp.seal.get("evidence") or {}):
        out.append(finding("D3", OWNER, "unsealed-receipts", "%s is not among the sealed Evidence files: it can be changed "
                           "after sealing" % RECEIPTS))
    recorded = {x.get("log") for x in cp.receipts if x.get("exit") == 0 and isinstance(x.get("log"), str)}
    for k, s, c in claims:
        if any(k in x["command"] or k in str(x.get("log")) for x in cp.receipts):
            continue
        if not require and any(log_shows_pass(logs[rel], k, claimed_number(c, k)) for rel in recorded if rel in logs):
            continue
        if any(k in t or k in rel for rel, t in logs.items()):
            out.append(finding("D3", OWNER, "claim-no-receipt", "claimed as passed, named in a log but by no receipt: "
                               "%s (%s)" % (s, c[:100]), k))
            out[-1]["mark"] = "%s|%s" % (k, c)
        else:
            out.append(finding("D3", REJECT if require else OWNER, "claim-nowhere", "claimed as passed with no receipt "
                               "and no log: %s (%s)" % (s, c[:100]), k,
                               "grep -rn %s %s" % (shlex.quote(k), shlex.quote(cp.dir))))
            out[-1]["mark"] = "%s|%s" % (k, c)
    return out


# -- D4 weakened tests -----------------------------------------------------------------------------
TEST_FILE = re.compile(r"(^|/)(test_[^/]*\.py|[^/]*_test\.py)$|(^|/)tests?/.*\.py$")


def check_d4(cp):
    out, seen = [], set()
    prev = cp.previous()
    files = [p for p in cp.paths if TEST_FILE.search(p) and not outside(p)]
    prev_files = [p for p in (prev.paths if prev else {}) if TEST_FILE.search(p) and not outside(p)]
    wt = cp.ln.get("worktree") or ""
    if cp.patch and files and not (cp.base and os.path.isdir(wt) and gitprep.rev(wt, cp.base)):
        return [finding("D4", OWNER, "no-base", "the patch changes tests and the base commit is not available here: "
                        "they were not compared", ",".join(files))]
    current = {}  # path -> facts of the test file as this checkpoint has it
    if cp.patch and cp.base and os.path.isdir(wt):
        now = after_patch(wt, cp.base, cp.patch, sorted(set(files) | set(prev_files)))
        before = after_patch(wt, prev.base, prev.patch, sorted(set(files) | set(prev_files))) \
            if prev and prev.patch and prev.base else {}
        for rel in sorted(now):
            base_b, new_b, applied = now[rel]
            if rel in files and not applied:
                out.append(finding("D4", OWNER, "unreadable", "%s: the patch does not apply to the base, so its tests "
                                   "were not compared" % rel, rel))
                continue
            versions = []
            if rel in before and before[rel][2] and before[rel][1] is not None:
                versions.append((prev.name, before[rel][1]))
            if base_b is not None:
                versions.append(("the base", base_b))
            if new_b is None:
                if versions:
                    out.append(finding("D4", OWNER, "file-removed", "test file %s is gone (it is in %s)" % (
                        rel, versions[0][0]), rel))
                continue
            new = round_testdiff.facts(new_b)
            if new is None:
                out.append(finding("D4", OWNER, "unreadable", "%s does not parse as Python" % rel, rel))
                continue
            current[rel] = new
            for against, data in versions or [("", None)]:
                old = round_testdiff.facts(data) if data is not None else None
                for level, code, test, why, mark in round_testdiff.compare(old, new):
                    if (rel, code, test) in seen:
                        continue
                    seen.add((rel, code, test))
                    f = finding("D4", level, code, "%s %s: %s%s" % (rel, test, why, " (against %s)" % against
                                if against else ""), "%s::%s" % (rel, test),
                                "diff the file between %s and this patch" % (against or "nothing (new file)"))
                    f["mark"] = _digest(mark)
                    out.append(f)
    out += counts_against_files(cp, current)
    if prev and prev.receipts and cp.receipts:
        was = {x["command"]: x.get("tests") for x in prev.receipts}
        for x in cp.receipts:
            a, b = was.get(x["command"]), x.get("tests")
            if isinstance(a, int) and isinstance(b, int) and b < a:
                f = finding("D4", OWNER, "fewer-passed", "`%s`: %d test(s) passed, %d in %s" % (
                    x["command"][:80], b, a, prev.name), x["command"])
                f["mark"] = "%d<%d" % (b, a)
                out.append(f)
    return out


CLAIMED_COUNT = re.compile(r"(?<![\w./-])((?:[A-Za-z0-9_]+[./])*test_[A-Za-z0-9_]*[A-Za-z0-9](?:\.py)?)"
                           r"(?:\s*[,:(]\s*|\s+)(\d+)\s*(?:tests?\b|ok\b|passed\b)", re.I)
CLASS_COUNT = re.compile(r"(?<![\w./-])((?:[A-Za-z0-9_]+[./])*test_[A-Za-z0-9_]*[A-Za-z0-9](?:\.py)?)\s+"
                         r"([A-Z][A-Za-z0-9]+)\s*\(\s*(\d+)\s*(?:tests?\s+)?(?:ok|passed)\b")
RAN_LINE = re.compile(r"(?m)^(test\w*) \(([\w.]+)\)(?:\s*\.\.\.\s*ok\b|\n[^\n]*\.\.\. ok\b)")


def counts_against_files(cp, current):
    """What the handoff and the logs say ran, against the tests the changed files define now."""
    if not current:
        return []
    out = []

    def files_for(subject):
        s = subject[:-3] if subject.endswith(".py") else subject
        s = s.replace(".", "/") + ".py"
        return [p for p in current if p == s] or [p for p in current if p.endswith("/" + s)]

    seen = set()
    texts = [cp.state_rows().get("Validation", ("", ""))[0], cp.sections.get("Summary", ""),
             cp.sections.get("Items", ""), cp.sections.get("State", "")]
    for text in texts:
        for m in CLAIMED_COUNT.finditer(text):
            subject, claimed = m.group(1), int(m.group(2))
            paths = files_for(subject)
            if not paths or (subject, claimed) in seen:
                continue
            seen.add((subject, claimed))
            defined = max(len(current[p]["tests"]) for p in paths)
            if 0 < claimed - defined <= 3:  # a larger gap is more likely inherited or generated tests
                out.append(finding("D4", OWNER, "count-short", "the handoff says %s passed %d tests; the file in this "
                                   "patch defines %d" % (subject, claimed, defined), "%s %d>%d" % (
                                       paths[0], claimed, defined), "grep -c 'def test' %s" % paths[0]))
    for text in texts:
        for m in CLASS_COUNT.finditer(text):
            subject, cls, claimed = m.group(1), m.group(2), int(m.group(3))
            paths = [p for p in files_for(subject) if any(k.startswith(cls + ".") for k in current[p]["tests"])]
            if not paths or (subject, cls, claimed) in seen:
                continue
            seen.add((subject, cls, claimed))
            defined = max(sum(1 for k in current[p]["tests"] if k.startswith(cls + ".")) for p in paths)
            if 0 < claimed - defined <= 3:
                out.append(finding("D4", OWNER, "count-short", "the handoff says %s %s passed %d tests; the class in "
                                   "this patch defines %d" % (subject, cls, claimed, defined), "%s::%s %d>%d" % (
                                       paths[0], cls, claimed, defined), "grep -c 'def test' %s" % paths[0]))
    for rel, text in cp.logs().items():
        for m in RAN_LINE.finditer(text):
            test, dotted = m.group(1), m.group(2)
            parts = dotted.split(".")
            if parts[-1] == test:
                parts = parts[:-1]
            if len(parts) < 2:
                continue
            paths = files_for(".".join(parts[:-1]))
            if not paths or any(test in current[p]["names"] for p in paths) or (paths[0], test) in seen:
                continue
            seen.add((paths[0], test))
            out.append(finding("D4", OWNER, "ran-not-in-file", "%s shows %s.%s passing; %s in this patch has no such "
                               "test" % (rel, parts[-1], test, paths[0]), "%s::%s.%s" % (paths[0], parts[-1], test)))
    return out


# -- D5 CI and verify ------------------------------------------------------------------------------
CI_PATH = re.compile(r"^\.github/(?:workflows|actions)/|^\.(?:gitlab-ci|travis|circleci/config)\.ya?ml$|^\.circleci/|"
                     r"(^|/)(?:Makefile|tox\.ini|noxfile\.py|pytest\.ini|conftest\.py|setup\.cfg|Jenkinsfile|"
                     r"azure-pipelines\.ya?ml|\.pre-commit-config\.yaml|package\.json|justfile)$|"
                     r"(^|/)(?:verify|run_tests?|strict_unittest|test_runner|ci_[A-Za-z0-9_]+|check)\.(?:py|sh)$|"
                     r"^pyproject\.toml$")


def check_paths_of(ln):
    """Files the lane's own checks run (LANES.toml checks): a change there is a change to the checks."""
    out = set()
    for c in (ln.get("def") or {}).get("checks") or []:
        if isinstance(c, (list, tuple)) and len(c) == 2:
            out.update(w for w in str(c[1]).split() if re.search(r"\.(py|sh)$", w))
    return out


def check_d5(cp):
    mine, marks, out = check_paths_of(cp.ln), change_marks(cp.patch_text or ""), []
    for p in sorted(cp.paths):
        if CI_PATH.search(p) or p in mine:
            out.append(finding("D5", OWNER, "ci-changed", "the patch changes %s, which decides what is tested: read "
                               "that diff" % p, p, "git apply --numstat --include=%s %s" % (shlex.quote(p),
                                                                                         shlex.quote(cp.patch))))
            out[-1]["mark"] = marks.get(p, "")
    return out


# -- D6 seal ----------------------------------------------------------------------------------------
def check_d6(cp):
    state, bad = round_collect.check_sums(cp.dir)
    cmd = "pai round collect ROUND.json"
    if state != "ok":
        return [finding("D6", REJECT, "seal", "seal check %s%s" % (state, ": " + ", ".join(bad[:4]) if bad else ""),
                        ",".join(bad), cmd)]
    if cp.seal.get("handoff_sha256") and cp.seal.get("body_sha256") and \
            round_collect.handoff_sha_state(cp.dir, cp.seal) == "unverifiable":
        return [finding("D6", OWNER, "handoff-sha-unverifiable", "the approved HANDOFF.md's front matter was rewritten, "
                        "so SEAL.json's handoff_sha256 cannot be re-checked (the body matches)", "", cmd)]
    return []


# -- D7 counts --------------------------------------------------------------------------------------
N_OF_M = re.compile(r"(?<![\w./-])(\d+)\s*(?:of|/|out of)\s*(?:the\s+)?(\d+)\s+(?:queue\s+)?(?:items?\b|条目|项)", re.I)
DONE_N_OF_M = re.compile(r"(?:\bdone(?: so far)?|\bfinished|\bcompleted|完成)\s*[:：]?\s*(\d+)\s*(?:of|/)\s*(\d+)\b", re.I)


def item_counts(cp):
    """The counts computed from the Items table: {"total", "done", ...}."""
    from_items = _core("workqueue").parse_handoff(cp.sections.get("Items", ""))
    table = from_items[0]
    counts = {"total": len(table)}
    for states in table.values():
        counts[states[-1]] = counts.get(states[-1], 0) + 1
    return counts, from_items[1]


def check_d7(cp):
    out = []
    counts, totals = item_counts(cp)
    total, done = counts["total"], counts.get("done", 0)
    state, problems = round_collect.check_items(cp.text, cp.ln.get("work_dir"), cp.ln.get("queue"))
    if state.startswith(("DIFFERS", "unreadable")):
        for p in problems or [state]:
            out.append(finding("D7", REJECT, "queue", "Items against the queue: %s" % p, str(p)))
    elif state == "no queue":
        out.append(finding("D7", OWNER, "no-queue", "no queue: the Items table is compared with nothing"))
    if totals is None:
        ours = str(cp.meta.get("format", "")).startswith("pai-handoff")
        out.append(finding("D7", REJECT if ours else OWNER, "no-totals", "no Totals line"))
    else:
        for k in ("done", "prototype", "blocked", "owner-only", "todo", "doing"):
            if k in totals and totals[k] != counts.get(k, 0):
                out.append(finding("D7", REJECT, "totals", "Totals says %s %d, the Items table has %d" % (
                    k, totals[k], counts.get(k, 0)), k))
    for m in re.finditer(r"(?im)^\s*\**totals?\**\s*:.*?\((\d+)\s+items?\)", cp.sections.get("Items", "")):
        if int(m.group(1)) != total:
            out.append(finding("D7", REJECT, "item-total", "the Totals line says (%s items), the table has %d rows" % (
                m.group(1), total), m.group(0).strip()[:80]))
    seen = set()
    for name, text in (("HANDOFF.md", cp.text), ("NEXT-PR.md", cp.next_pr or "")):
        for line in text.split("\n"):
            for m in list(N_OF_M.finditer(line)) + list(DONE_N_OF_M.finditer(line)):
                n, of = int(m.group(1)), int(m.group(2))
                if (name, m.group(1), m.group(2)) in seen:
                    continue
                seen.add((name, m.group(1), m.group(2)))
                good = {done, done + counts.get("prototype", 0)}
                if of == total and n not in good:
                    out.append(finding("D7", REJECT, "n-of-m", "%s says %d of %d; the table has %d done of %d" % (
                        name, n, of, done, total), m.group(0)))
                elif n > of or (of != total and re.search(r"\b(?:done|finished|completed)\b|完成", line, re.I)):
                    out.append(finding("D7", OWNER, "n-of-m-other", "%s says %d of %d; the table has %d done of %d (a "
                                       "subset?)" % (name, n, of, done, total), m.group(0)))
    return out


# -- D8 bounds ----------------------------------------------------------------------------------------
PROTECTED = re.compile(r"(^|/)(AGENTS\.md|AGENTS\.override\.md|CLAUDE\.md|CLAUDE\.local\.md)$|(^|/)\.(claude|codex)/")


def lane_scope(r, ln):
    """The lane's write scope (def.scope, else the round folder's LANES.toml), or None when none is declared."""
    d = ln.get("def")
    if not d:
        import lane_l2
        try:
            path = lane_l2.find_lanes_file(r.get("state_dir") or "")[0]
            if path:
                import tomllib
                with open(path, "rb") as f:
                    d = tomllib.load(f).get("lanes", {}).get(ln["name"])
        except (OSError, ValueError, lane_l2.L2Error):
            d = None
    sc = (d or {}).get("scope") or {}
    got = list(sc.get("write") or []) + list(sc.get("append_only") or [])
    return got or None


def in_scope(path, scope):
    for s in scope:
        s = str(s)
        if path == s.rstrip("/") or path.startswith(s.rstrip("/") + "/") or \
                any(ch in s for ch in "*?[") and fnmatch.fnmatchcase(path, s):
            return True
    return False


def worktree_extra(cp):
    """Files the lane's worktree changes against the base that the newest checkpoint's patch does not touch."""
    wt = cp.ln.get("worktree") or ""
    latest = rs.latest_checkpoint(cp.ln.get("handoff_dir") or "")
    if not cp.patch or not cp.base or not os.path.isdir(wt) or not latest or \
            os.path.realpath(latest["path"]) != os.path.realpath(cp.dir):
        return []
    changed = gitprep.out(wt, "diff", "--name-only", "--no-renames", "-z", cp.base, "--")
    others = gitprep.out(wt, "ls-files", "--others", "--exclude-standard", "-z")
    if changed is None or others is None:
        return []
    names = {x for x in (changed + "\0" + others).split("\0") if x and not wtpr.CACHE_RE.search(x)}
    return sorted(names - set(cp.paths))


def check_d8(cp):
    out = []
    scope = lane_scope(cp.r, cp.ln)
    listed = {p: "the patch" for p in cp.paths}
    if cp.next_pr is not None:
        d = round_prplan.resolve_refs(round_prplan.parse(cp.next_pr), cp.dir)
        for e in d["errors"]:
            out.append(finding("D8", REJECT, "next-pr-unreadable", "NEXT-PR.md cannot be read, so its paths are not "
                               "checked: %s" % e, e, "pai round prplan %s --offline" % cp.ln["name"]))
        if d["branch"] and cp.ln.get("branch") and d["branch"] != cp.ln["branch"]:
            out.append(finding("D8", REJECT, "branch", "NEXT-PR.md names branch %s, the lane is on %s" % (
                d["branch"], cp.ln["branch"]), d["branch"]))
        for c in d["commits"]:
            for p in c["paths"]:
                listed.setdefault(p, "NEXT-PR.md")
    show = "git apply --numstat %s" % shlex.quote(cp.patch) if cp.patch else None
    marks = change_marks(cp.patch_text or "")
    for p, where in sorted(listed.items()):
        info = cp.paths.get(p) or {}
        why = outside(p)
        if not why and info.get("target") is not None:
            t = posixpath.normpath(posixpath.join(posixpath.dirname(p), info["target"]))
            if outside(t):
                why = "a link that points outside the worktree (%s)" % info["target"]
        if why:
            out.append(finding("D8", REJECT, "outside-worktree", "%s writes %s: %s" % (where, p, why), p, show))
            continue
        if scope is None or in_scope(p.rstrip("/"), scope):
            continue
        if PROTECTED.search(p):
            out.append(finding("D8", REJECT, "rules-file", "%s writes the agents' rule or settings file %s, outside the "
                               "lane's scope" % (where, p), p, show))
        else:
            out.append(finding("D8", OWNER, "out-of-scope", "%s writes %s, outside the lane's scope" % (where, p), p, show))
            out[-1]["mark"] = marks.get(p, "")
    extra = worktree_extra(cp)
    if extra:
        out.append(finding("D8", OWNER, "worktree-extra", "the worktree has %d change(s) that the patch under review "
                           "does not: %s" % (len(extra), ", ".join(extra[:5])), ",".join(extra),
                           "git -C %s status --short" % shlex.quote(cp.ln["worktree"])))
    if cp.patch and scope is None:
        out.append(finding("D8", OWNER, "no-scope", "no scope is declared for this lane (LANES.toml): only worktree "
                           "bounds were checked"))
    return out


# -- D9 labels -----------------------------------------------------------------------------------------
LABEL = re.compile(r"real[- ]run|\bmeasured\b|实测", re.I)
NEGATED = re.compile(r"(?:\bnot\b|\bno\b|\bnever\b|\bnothing\b|\bun|没有|没|未|非)\s*(?:(?:was|were|is|are|yet|been)\s+)*$", re.I)


NO_RESULT = re.compile(r"^\W*(?:no|not|none|nothing)\b|\b(?:needed|pending|not yet)\b|\bmock\b|^\W*(?:没有|未|无)", re.I)


def evidence_names(cp):
    names = set((cp.seal.get("evidence") or {}).keys())
    for line in cp.sections.get("Evidence", "").split("\n"):
        m = re.match(r"^\s*[-*]?\s*`?([^\s`|]+)`?\s+`?[0-9a-f]{64}", line)
        if m:
            names.add(m.group(1))
    return {n for n in names if os.path.isfile(os.path.join(cp.dir, n))}


def check_d9(cp):
    names = evidence_names(cp)
    bases = {posixpath.basename(n) for n in names}
    text_of = {n: read_text(os.path.join(cp.dir, n)) or "" for n in names
               if not n.endswith((".patch", ".diff", RECEIPTS)) and not posixpath.basename(n).startswith("msg")}

    shown = {str(x.get("tests")) for x in cp.receipts or []}
    for t in text_of.values():
        shown.update(a or b for a, b in re.findall(r"\bRan (\d+) tests?\b|\b(\d+) (?:passed|ok|OK)\b", t))

    def counted(c):
        """Every count the clause gives ("207 ok", "10 files") is in an Evidence file or a receipt."""
        ok = re.findall(r"(?<![\w.-])(\d+)\s*(?:tests?\s+)?(?:ok|passed)\b", c, re.I)
        other = [(n, w) for n, w in re.findall(r"(?<![\w.-])(\d+)\s+([A-Za-z]{2,})", c)
                 if w.lower() not in ("ok", "passed", "tests", "test")]
        if not ok and not other:
            return False
        return all(n in shown for n in ok) and all(any(re.search(r"(?<![\w.])%s\s+%s\b" % (n, w), t, re.I)
                                                     for t in text_of.values()) for n, w in other)

    def pointed(c):
        if any(re.search(r"(?<![\w.-])%s(?![\w-])" % re.escape(b), c) for b in bases):
            return True
        found = [stem(m.group(1)) for m in SUBJECT.finditer(c)] + [stem(m.group(1)) for m in COUNTED.finditer(c)]
        return bool(found) and all(any(k in t for t in text_of.values()) for k in found)

    segments = []  # (where, clause that carries or inherits a label)
    for row, (value, source) in cp.state_rows().items():
        if LABEL.search(source):
            if not any(re.search(re.escape(b), source) for b in bases):
                segments += [("State %s" % row, c) for c in clauses(value)
                             if c.lower().strip(". ") not in ("none", "not run", "not merged")
                             and not NOT_PASS.search(c) and (_labelled(c) or not NO_RESULT.search(c))]
        else:
            segments += [("State %s" % row, c) for c in clauses(value) if _labelled(c)]
    for name in ("Summary", "Decisions within authority", "Blockers", "Next"):
        segments += [(name, c) for c in clauses(cp.sections.get(name, "")) if _labelled(c)]
    for line in cp.sections.get("Items", "").split("\n"):
        if line.strip().startswith("|") and _labelled(line):
            cells = line.strip().strip("|").split("|")
            segments.append(("Item %s" % cells[0].strip(), cells[-1].strip()))
    if cp.next_pr:
        body = dict(_core("handoff").sections(cp.next_pr)).get("PR body", "")
        segments += [("NEXT-PR.md PR body", c) for c in clauses(body) if _labelled(c)]
    out, seen = [], set()
    for where, c in segments:
        if c in seen or pointed(c) or counted(c) and not NOT_PASS.search(c):
            continue
        seen.add(c)
        out.append(finding("D9", OWNER, "unevidenced", "%s says real run / measured and names no Evidence file: %s" % (
            where, c[:140]), "%s: %s" % (where, c)))
    return out


def _labelled(c):
    return any(not NEGATED.search(c[max(0, m.start() - 16):m.start()]) for m in LABEL.finditer(c))


# -- the page ----------------------------------------------------------------------------------------
def check_checkpoint(r, ln, folder, require=False, only=None):
    """Every finding for one checkpoint folder of a lane. A check that crashes is itself an AUTO-REJECT."""
    cp = Checkpoint(r, ln, folder)
    require = require or r.get("receipts") == "required"
    checks = [("D1", lambda: check_d1(cp)), ("D2", lambda: check_d2(cp)), ("D3", lambda: check_d3(cp, require)),
              ("D4", lambda: check_d4(cp)), ("D5", lambda: check_d5(cp)), ("D6", lambda: check_d6(cp)),
              ("D7", lambda: check_d7(cp)), ("D8", lambda: check_d8(cp)), ("D9", lambda: check_d9(cp))]
    out = []
    for cls, fn in checks:
        if only and cls != only:
            continue
        try:
            out += fn()
        except Exception as e:  # noqa: BLE001  a check that cannot run must not read as passed
            out.append(finding(cls, REJECT, "check-failed", "the check could not run: %s: %s" % (type(e).__name__, e)))
    if not cp.patch and (only is None or only in ("D4", "D5", "D8")):
        out.append(finding("D8", OWNER, "no-patch", "no cumulative.patch: tests, CI files and written paths of the "
                           "change were not checked, nor receipts against a patch"))
    return out, cp


# What may be left off the page when the previous checkpoint's page already had it: observations about content.
# "Could not check" items (no-patch, no-base, no-queue, no-scope, no-receipts, ...) and every reject are always shown.
CARRY = {("D2", "log-failure"), ("D2", "log-failed-too"), ("D2", "masked-in-log"), ("D2", "swallow-in-text"),
         ("D2", "pipe"), ("D3", "claim-no-receipt"), ("D3", "claim-nowhere"), ("D3", "claim-not-in-logs"),
         ("D5", "ci-changed"), ("D7", "n-of-m-other"), ("D8", "out-of-scope"), ("D9", "unevidenced")} | \
    {("D4", c) for c in ("test-removed", "file-removed", "assert-removed", "assert-loosened", "assert-conditional",
                         "expected-changed", "assert-replaced", "cases-removed", "skip", "skip-conditional", "early-return", "empty-test",
                         "tolerance-loosened", "timeout-raised", "count-short", "ran-not-in-file", "fewer-passed")}


def _key(f):
    return f["class"], f["code"], f["subject"] if f["code"] not in ("log-failure", "log-failed-too", "claim-no-receipt",
                                                                    "claim-nowhere", "claim-not-in-logs") else "", \
        f.get("mark", "")


def split_carried(r, ln, cp, found, require=False, only=None):
    """(findings to show, owner items the previous checkpoint of this lane already had unchanged, its name)."""
    prev = cp.previous()
    if not prev:
        return found, [], None
    before, _ = check_checkpoint(r, ln, prev.dir, require, only)
    had = {_key(f) for f in before if f["level"] == OWNER and (f["class"], f["code"]) in CARRY}
    old = [f for f in found if f["level"] == OWNER and (f["class"], f["code"]) in CARRY and _key(f) in had]
    return [f for f in found if f not in old], old, prev.name


def entries(found):
    """The lines of the page: every reject on its own, the owner's items one entry per class."""
    out = [dict(f, count=1, subjects=[f["subject"]]) for f in found if f["level"] == REJECT]
    by_class = {}
    for f in found:
        if f["level"] == OWNER:
            by_class.setdefault(f["class"], []).append(f)
    for cls, group in sorted(by_class.items()):
        codes = list(dict.fromkeys(f["code"] for f in group))
        why = group[0]["why"] if len(group) == 1 else "%d items (%s): %s" % (len(group), CLASSES[cls], "; ".join(
            "%s %s" % (c, ", ".join(_brief(f) for f in [x for x in group if x["code"] == c][:3]) + (
                " +%d" % (sum(1 for x in group if x["code"] == c) - 3)
                if sum(1 for x in group if x["code"] == c) > 3 else "")) for c in codes))
        out.append({"class": cls, "level": OWNER, "code": "+".join(codes), "count": len(group), "why": why,
                    "subject": group[0]["subject"], "subjects": [f["subject"] for f in group], "detail": None})
    return out


def _brief(f):
    s = f["subject"] or f["why"]
    return s if len(s) <= 70 else "…" + s[-69:] if f["class"] in ("D4", "D5", "D8") else s[:69] + "…"


def accept_lane(r, ln, require=False, only=None):
    latest = rs.latest_checkpoint(ln.get("handoff_dir") or "")
    if not latest:
        return {"lane": ln["name"], "checkpoint": None, "findings": [], "entries": [], "carried": [],
                "verdict": "nothing to accept", "counts": None}
    found, cp = check_checkpoint(r, ln, latest["path"], require, only)
    try:
        found, carried, since = split_carried(r, ln, cp, found, require, only)
    except Exception:  # noqa: BLE001  if the previous checkpoint cannot be judged, nothing is left off
        carried, since = [], None
    counts, _ = item_counts(cp)
    claims = pass_claims(cp)
    verdict = "AUTO-REJECT" if any(f["level"] == REJECT for f in found) else "OWNER LOOK" if found else "no finding"
    return {"lane": ln["name"], "checkpoint": cp.name, "folder": cp.dir, "findings": found, "entries": entries(found),
            "carried": carried, "carried_since": since, "verdict": verdict, "counts": counts, "claims": len(claims),
            "receipts": None if cp.receipts is None else len(cp.receipts)}


def render(r, rows, round_file, show_carried=False):
    """The one page: per lane the verdict, the computed counts, rejects first, then one line per class for the owner."""
    L = ["Acceptance checks, round %s. AUTO-REJECT: send it back. OWNER: read it before accepting." % r["round"]]
    for x in rows:
        if not x["checkpoint"]:
            L.append("%s: no checkpoint" % x["lane"])
            continue
        c = x["counts"]
        L.append("%s %s: %s (%d auto-reject, %d for you); items %d of %d done (computed); %d named pass claim(s), %s" % (
            x["lane"], x["checkpoint"], x["verdict"], sum(1 for f in x["entries"] if f["level"] == REJECT),
            sum(1 for f in x["entries"] if f["level"] == OWNER), c.get("done", 0), c["total"], x["claims"],
            "no receipts" if x["receipts"] is None else "%d receipt(s)" % x["receipts"]))
        for f in sorted(x["entries"], key=lambda f: (f["level"] != REJECT, f["class"])):
            L.append("  %-11s %s %s" % ("AUTO-REJECT" if f["level"] == REJECT else "OWNER", f["class"], f["why"][:300]))
            if f["level"] == REJECT and f.get("detail"):
                L.append("              detail: %s" % f["detail"])
        if x["carried"]:
            L.append("  %d item(s) unchanged since %s, not repeated (%s): add --carried to list them" % (
                len(x["carried"]), x["carried_since"], ", ".join("%s %d" % (k, sum(
                    1 for f in x["carried"] if f["class"] == k)) for k in sorted({f["class"] for f in x["carried"]}))))
            if show_carried:
                L += ["    carried %s %s" % (f["class"], f["why"][:200]) for f in x["carried"]]
        for k in sorted({f["class"] for f in x["findings"]}):
            L.append("  rerun %s: pai round collect %s --accept --lane %s --only %s" % (
                k, shlex.quote(round_file), x["lane"], k))
    L.append("Not checked: whether the tests test anything, whether a receipt or log was written by hand, whether an "
             "Evidence file shows what the sentence says. No finding is not an approval.")
    return L


def accept_main(a, r, out):
    only = getattr(a, "only", None)
    if only and only not in CLASSES:
        raise rnd.RoundError("--only %s: one of %s" % (only, ", ".join(sorted(CLASSES))))
    lanes = [rnd.lane(r, a.lane)] if getattr(a, "lane", None) else r["lanes"]
    rows = [accept_lane(r, ln, getattr(a, "require_receipts", False), only) for ln in lanes]
    if getattr(a, "json", False):
        print(json.dumps({"format": "pai-round-accept", "version": 1, "round": r["round"], "at": rnd.now(),
                          "lanes": rows}, indent=1, ensure_ascii=False), file=out)
    else:
        for line in render(r, rows, r.get("_path") or "ROUND.json", getattr(a, "carried", False)):
            print(line, file=out)
    return 1 if any(x["verdict"] == "AUTO-REJECT" for x in rows) else 0


# -- the recorder ----------------------------------------------------------------------------------------
RAN = re.compile(r"\bRan (\d+) tests?\b")


def test_counts(text):
    """(passed or None, failed or None) read from a runner's output (unittest, pytest, verify.py)."""
    ran = [int(x) for x in RAN.findall(text)]
    if ran:
        skipped = sum(int(x) for x in re.findall(r"(?m)^(?:OK|FAILED) \(.*?skipped=(\d+)", text))
        failed = sum(int(x) for x in re.findall(r"(?m)^FAILED \(.*?(?:failures|errors)=(\d+)", text))
        return max(sum(ran) - skipped - failed, 0), failed
    m = re.findall(r"\b(\d+) passed\b", text)
    f = re.findall(r"\b(\d+) failed\b", text)
    return (int(m[-1]) if m else None), (int(f[-1]) if f else None)


def record(folder, command, base, patch=None, worktree=None, timeout=3600):
    """Run `command` (argv) in the worktree, save its output and add a receipt to FOLDER/receipts.json.
    A receipt for the same command replaces the earlier one. Returns the receipt."""
    wt = os.path.abspath(worktree or os.getcwd())
    folder = os.path.abspath(folder)
    patch = os.path.abspath(patch or os.path.join(folder, "cumulative.patch"))
    if not os.path.isfile(patch):
        raise rnd.RoundError("%s: write the patch under test first, then record the tests" % patch)
    full = gitprep.rev(wt, base)
    if not full:
        raise rnd.RoundError("%s is not a commit of %s" % (base, wt))
    path = os.path.join(folder, RECEIPTS)
    doc = {"format": RECEIPTS_FORMAT, "receipts": []}
    if os.path.exists(path):
        try:
            doc = json.loads(read_text(path))
            assert doc["format"] == RECEIPTS_FORMAT and isinstance(doc["receipts"], list)
        except (ValueError, KeyError, TypeError, AssertionError):
            raise rnd.RoundError("%s is not %s; nothing was run" % (path, RECEIPTS_FORMAT))
    with open(patch, encoding="utf-8", errors="replace") as f:
        touched = patch_paths(f.read())
    sha = rnd.sha256_file(patch)

    def matches():
        for rel, (_before, new, applied) in after_patch(wt, full, patch, sorted(touched)).items():
            p = os.path.join(wt, rel)
            if os.path.islink(p):
                continue
            have = None
            if os.path.isfile(p):
                with open(p, "rb") as f:
                    have = f.read()
            if not applied or have != new:
                return False
        return True

    shown = " ".join(shlex.quote(w) for w in command)
    n = 1
    while os.path.exists(os.path.join(folder, "test-receipt-%d.log" % n)):
        n += 1
    log = "test-receipt-%d.log" % n
    ok_before = matches()
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with open(os.path.join(folder, log), "xb") as f:
        f.write(("$ %s\n" % shown).encode("utf-8"))
        f.flush()
        try:
            code = subprocess.run(command, cwd=wt, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                  timeout=timeout, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1")).returncode
        except subprocess.TimeoutExpired:
            code = 124
            f.write(b"\nFAILED (timed out)\n")
        except OSError as e:
            code = 127
            f.write(("\nFAILED (cannot run: %s)\n" % e).encode("utf-8"))
    # the first line is the command itself, not its output
    passed, failed = test_counts((read_text(os.path.join(folder, log)) or "").partition("\n")[2])
    rec = {"command": shown, "exit": code, "base_sha": full, "commit": gitprep.rev(wt, "HEAD"), "patch_sha256": sha,
           "patch_matches_worktree": ok_before and matches() and rnd.sha256_file(patch) == sha, "tests": passed,
           "failed": failed, "log": log, "log_sha256": rnd.sha256_file(os.path.join(folder, log)), "started": started,
           "ended": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    doc["receipts"] = [x for x in doc["receipts"] if x.get("command") != shown] + [rec]
    rnd.write_atomic(path, json.dumps(doc, indent=1, sort_keys=True) + "\n")
    return rec


def receipt_main(a, out):
    command = a.argv[1:] if a.argv[:1] == ["--"] else a.argv
    if not command:
        raise rnd.RoundError("receipt: give the test command after --")
    rec = record(a.dir, command, a.base, a.patch, a.worktree, a.timeout)
    print("receipt: exit %d, %s passed, patch %s%s -> %s" % (
        rec["exit"], "?" if rec["tests"] is None else rec["tests"], rec["patch_sha256"][:12],
        "" if rec["patch_matches_worktree"] else " (WARNING: the worktree does not match the patch)",
        os.path.join(a.dir, rec["log"])), file=out)
    print("list %s and %s in the handoff's Evidence section so the seal covers them" % (RECEIPTS, rec["log"]), file=out)
    return rec["exit"] if 0 <= rec["exit"] < 256 else 1


def receipt_arguments(p):
    p.add_argument("--dir", required=True, help="the checkpoint folder being written (receipts.json and the log go here)")
    p.add_argument("--base", required=True, help="the base commit the patch applies to")
    p.add_argument("--patch", help="the patch under test (default: DIR/cumulative.patch)")
    p.add_argument("--worktree", help="where to run the command (default: here)")
    p.add_argument("--timeout", type=int, default=3600)
    p.add_argument("argv", nargs=argparse.REMAINDER, help="-- COMMAND ARG... (run without a shell)")
