"""pai round prplan: a lane's NEXT-PR.md as a `pai worktree publish` preview plan (wtpr).

    pai round prplan LANE [--commit N] [--next-pr FILE] [--offline] [--out PLAN.json]

NEXT-PR.md (written by the worker in its newest checkpoint, in the shape pai/prompts/next-pr.md
prescribes: ## Branch, ## Commits with '### Commit N' / 'git add list:' / 'Commit message:', ## PR body)
holds the branch, the commits in order and a PR body draft. The older one-line form still parses. A wtpr plan
is one commit, so this previews commit N (default 1) of the lane's worktree with exactly that
commit's paths (a folder stands for the files under it), its message, the PR title (the first
commit's subject) and the body draft.

The plan gets the fields that tie it to the round, as in the fusion design (§5.4):
  task             <ROUND>/<LANE>#<N>
  round, lane, commit, commits
  next_pr          path and sha256 of the NEXT-PR.md it came from
  handoff_sha256   the sha256 of the same checkpoint's HANDOFF.md (null when missing)
  queue_sha256     the sha256 of the lane's queue log (null when there is none)
It reads only; --out writes a new plan file (never overwrites, mode 0600). Publishing stays the
owner's: `pai worktree publish PLAN.json --expect-plan SHA --yes --draft|--ready`.
"""
import hashlib
import json
import os
import re

import round as rnd
import round_status as rs
import wtpr

COMMIT_RE = re.compile(r"^\s*(\d+)\.\s+`([^`]+)`")
BRANCH_RE = re.compile(r"(?:分支|branch)\s*[：:]\s*`?([A-Za-z0-9._/-]+)`?", re.I)

BULLET = r"^\s*(?:[-*+]\s+)?(?:\*\*)?"
BRANCH_LABEL_RE = re.compile(BULLET + r"(?:worker\s+branch|worker\s*分支名?|branch|分支名?)(?:\*\*)?\s*[：:](?:\*\*)?\s*"
                             r"`?([A-Za-z0-9._/-]+)`?", re.I)
COMMIT_HEAD_RE = re.compile(r"^#{2,4}\s*(?:commit\s*)?(\d+)\b", re.I)
# A heading of a path list: 'git add list:', 'git add list (no wildcards):', 'git add 列表：'. What follows the
# colon on the same line, if anything, is paths.
ADD_HEAD_RE = re.compile(BULLET + r"git[ -]add\s*(?:list|paths|files|列表)(?:\*\*)?\s*(?:[（(][^）)]*[）)])?"
                         r"(?:\*\*)?\s*(?:[：:](?:\*\*)?\s*(.*?))?\s*$", re.I)
ADD_RE = re.compile(BULLET + r"`?git add(?:\*\*)?\s+(.+?)`?\s*$", re.I)
MSG_RE = re.compile(BULLET + r"(?:commit\s+message|message|提交说明)(?:\*\*)?\s*[:：]?\s*$", re.I)
MSG_INLINE_RE = re.compile(r"commit message\s*[:：]\s*(\S.*?)(?:\n\s*\n|\Z)", re.I | re.S)
END_MSG_RE = re.compile(r"^\s*(?:publish metadata|items\s*:|checks?\s*:)", re.I)
REF_CP_RE = re.compile(r"(?:\bas in|\bsame (?:add list|files|paths) as(?: in)?|同|见)\s*`?(cp-[A-Za-z0-9]+)/NEXT-PR\.md", re.I)
REF_COMMIT_RE = re.compile(r"(?:\bsame (?:add list|files|paths) as(?: in)?|同)\s*commit\s*(\d+)", re.I)
# 'The add list of commit 2 plus two new files:' followed by those files.
PLUS_RE = re.compile(r"^\s*(?:the\s+)?add list of commit\s*(\d+)\s+plus\b.*[:：]\s*$", re.I)
BAD_PATH_CHARS = set("*?[]{}():;,|<>$\"'`")


def _sections(text):
    """[(heading, [lines])] for the '## ' sections (### subsections stay inside their section)."""
    out, cur = [], None
    for line in text.splitlines():
        if line.startswith("## ") and not line.startswith("### "):
            cur = (line[3:].strip(), [])
            out.append(cur)
        elif cur is not None:
            cur[1].append(line)
    return out


def _branch_from_section(lines):
    """The '## Branch' section: a labelled line ('- Worker branch: `worker/x`'), else the first word of its
    first line ('worker/x; base SHA; target main'). Base and target lines are never read as the branch."""
    for line in lines:
        m = BRANCH_LABEL_RE.match(line)
        if m:
            return m.group(1)
    for line in lines:
        if line.strip():
            w = re.split(r"[\s,;，；]+", re.sub(r"^\s*[-*+]\s+", "", line).strip().strip("*`"))[0].strip("*`").rstrip(".")
            return w if re.match(r"^[A-Za-z0-9._/-]*[A-Za-z0-9][A-Za-z0-9._/-]*$", w) else None
    return None


def _bad_path(p):
    """Why this word cannot be one literal path of an add list, or None."""
    if not p:
        return "an empty path"
    if any(ch.isspace() for ch in p):
        return "more than one word"
    if BAD_PATH_CHARS & set(p):
        return "wildcards or punctuation"
    if p.startswith("-"):
        return "an option, not a path"
    if p.rstrip("/") in ("", "."):
        return "the whole tree"
    return None


def _add(commit, words):
    for w in words:
        if w == "--":
            continue
        p = w.strip("`")
        why = _bad_path(p)
        if why:
            commit["errors"].append("%r in the add list is not a path (%s)" % (w, why))
        else:
            commit["paths"].append(p)


def _new_commit(n, message=""):
    return {"n": n, "message": message, "paths": [], "errors": [], "ref": None, "plus": None,
            "message_file": None}


def _inline_message(commit, text):
    """'Commit message: `msg.txt` in this folder, first line "X"' or 'Commit message: `X`'."""
    m = MSG_INLINE_RE.search(text)
    if not m:
        return
    rest = " ".join(m.group(1).split())
    tick = re.search(r"`([^`]+)`", rest)
    first = re.search(r"first line\s*[\"“]([^\"”]+)[\"”]", rest, re.I)
    if tick and re.search(r"\.(?:txt|md)\b", tick.group(1)):
        commit["message_file"] = tick.group(1).split()[0]
    elif tick and rest.startswith("`"):
        commit["message"] = commit["message"] or tick.group(1).strip()
    if first:
        commit["message"] = commit["message"] or first.group(1).strip()


def _template_commits(lines):
    """Commits in the next-pr.md template shape: '### Commit N', 'git add list:' + one path per line,
    'Commit message:' + the message (indented or not) up to the publish-metadata line. A list that cannot be
    read goes into the commit's errors; nothing is guessed."""
    commits, cur, mode, msg, block, fence = [], None, None, [], [], False

    def close():
        if cur is None:
            return
        text = "\n".join(l for l in msg if not l.strip().startswith("```")).rstrip()
        lines_ = text.splitlines()
        ind = min([len(l) - len(l.lstrip()) for l in lines_ if l.strip()] or [0])
        text = "\n".join(l[ind:] for l in lines_).strip()
        cur["message"] = text.splitlines()[0].strip() if text else ""
        cur["full_message"] = text
        whole = "\n".join(block)
        if not text:
            _inline_message(cur, whole)
        if not cur["paths"]:
            ref = REF_CP_RE.search(whole)
            if ref:
                cur["ref"] = ("cp", ref.group(1))
            else:
                ref = REF_COMMIT_RE.search(whole)
                if ref:
                    cur["ref"] = ("commit", int(ref.group(1)))
            if not cur["ref"] and not cur["errors"]:
                cur["errors"].append("no add list could be read (write 'git add list:' and one path per line)")
    cont = False
    for line in lines:
        h = COMMIT_HEAD_RE.match(line)
        if h and not fence:
            close()
            cur, mode, msg, block, cont = _new_commit(int(h.group(1))), None, [], [], False
            commits.append(cur)
            continue
        if cur is None:
            continue
        block.append(line)
        s = line.strip()
        if s.startswith("```"):
            fence = not fence
            if mode == "add" and not fence and cur["paths"]:
                mode = None
            if mode == "msg" and not fence:
                mode = None
            continue
        if cont:  # the line after a trailing backslash
            cont = s.endswith("\\")
            _add(cur, s.rstrip("\\").split())
            continue
        if mode == "msg":
            if END_MSG_RE.match(line) and not fence:
                mode = None
            else:
                if line.strip() or msg:
                    msg.append(line)
                continue
        plus = PLUS_RE.match(line)
        if plus:
            cur["plus"], mode = int(plus.group(1)), "add"
            continue
        head = ADD_HEAD_RE.match(line)
        if head:
            mode = "add"
            if head.group(1):
                _add(cur, re.split(r"[\s,]+", head.group(1).strip()))
                mode = "added"
            continue
        if MSG_RE.match(line):
            mode = "msg"
            continue
        a = ADD_RE.match(line)
        if a:
            cont = a.group(1).endswith("\\")
            _add(cur, a.group(1).rstrip("\\").split())
            mode = None
            continue
        if mode == "add":
            if not s:
                if cur["paths"] or cur["errors"]:
                    mode = "added"
            elif END_MSG_RE.match(line) or MSG_INLINE_RE.search(line):
                mode = None
            else:
                _add(cur, [re.sub(r"^[-*+]\s+", "", s).strip("`")])
        elif mode == "added" and s:
            word = re.sub(r"^[-*+]\s+", "", s).strip("`")
            if (line.startswith("    ") or s.startswith(("- ", "* "))) and " " not in word and re.search(r"[./]", word):
                cur["errors"].append("%r follows the add list after a blank line: keep the list in one block" % word)
            else:
                mode = None
    close()
    return commits


def parse(text):
    """{"branch", "commits": [{"n", "message" (subject), "full_message", "paths", "errors", "ref"}], "body",
    "errors"} from NEXT-PR.md. Reads the shape pai/prompts/next-pr.md prescribes (R7-RUL-024); the older
    one-line form ('1. `message`' then 'git add PATH ...', 'Branch: x') still works. Anything it cannot read
    is listed in "errors" (see resolve_refs for lists that point at another commit or checkpoint)."""
    out = {"branch": None, "commits": [], "body": "", "errors": []}
    secs = _sections(text)
    branch_section = False
    for head, lines in secs:
        if head.lower().startswith("branch") and not out["branch"]:
            branch_section = True
            out["branch"] = _branch_from_section(lines)
    if not out["branch"]:
        m = BRANCH_RE.search(text)
        if m:
            out["branch"] = m.group(1)
    if branch_section and not out["branch"]:
        out["errors"].append("## Branch: no branch name could be read (write '- Worker branch: `NAME`')")
    for head, lines in secs:
        if head.lower().startswith("commits"):
            out["commits"] = _template_commits(lines)
    if not out["commits"]:
        cur = None
        for line in text.splitlines():
            c = COMMIT_RE.match(line)
            if c:
                cur = _new_commit(int(c.group(1)), c.group(2).strip())
                out["commits"].append(cur)
                continue
            a = ADD_RE.match(line)
            if a and cur is not None:
                _add(cur, a.group(1).split())
        for c in out["commits"]:
            if not c["paths"] and not c["errors"]:
                c["errors"].append("no add list could be read (a 'git add PATH ...' line under the commit)")
    for c in out["commits"]:
        c["full_message"] = c.get("full_message") or c["message"]
        out["errors"] += ["commit %s: %s" % (c["n"], e) for e in c["errors"]]
    for head, lines in secs:
        if "正文" in head or "body" in head.lower():
            out["body"] = "\n".join(lines).strip()
            break
    return out


def resolve_refs(d, folder, depth=0):
    """Fill what a parsed NEXT-PR.md takes from elsewhere: 'Same add list as commit 2', 'As in
    cp-A/NEXT-PR.md' (a sibling checkpoint folder of `folder`) and a message kept in a file of the folder.
    A reference that cannot be followed becomes an error. Changes d and returns it."""
    def miss(c, why):
        c["errors"].append(why)
        d["errors"].append("commit %s: %s" % (c["n"], why))
    for c in d["commits"]:
        if c["plus"]:
            src = next((x for x in d["commits"] if x["n"] == c["plus"] and x is not c), None)
            if src and src["paths"]:
                c["paths"] = list(src["paths"]) + [p for p in c["paths"] if p not in src["paths"]]
            else:
                miss(c, "it adds to the add list of commit %s, which has none" % c["plus"])
            c["plus"] = None
        if not c["paths"] and c["ref"]:
            kind, where = c["ref"]
            if kind == "commit":
                src = next((x for x in d["commits"] if x["n"] == where and x is not c), None)
                if src and src["paths"]:
                    c["paths"] = list(src["paths"])
                else:
                    miss(c, "it points at the add list of commit %s, which has none" % where)
            else:
                other = os.path.join(folder, os.pardir, where, "NEXT-PR.md")
                src = None
                if depth < 4 and os.path.isfile(other):
                    with open(other, encoding="utf-8", errors="replace") as f:
                        o = resolve_refs(parse(f.read()), os.path.dirname(other), depth + 1)
                    src = next((x for x in o["commits"] if x["n"] == c["n"] and x["paths"] and not x["errors"]), None)
                if src:
                    c["paths"] = list(src["paths"])
                    if not c["message"]:  # the same commit, written out in the earlier checkpoint
                        c["message"], c["full_message"] = src["message"], src["full_message"]
                else:
                    miss(c, "it points at %s/NEXT-PR.md, which has no readable add list for commit %s" % (where, c["n"]))
        name = c["message_file"]
        if name and os.path.basename(name) == name and os.path.isfile(os.path.join(folder, name)):
            with open(os.path.join(folder, name), encoding="utf-8", errors="replace") as f:
                text = f.read().strip()
            if text:
                c["message"], c["full_message"] = text.splitlines()[0].strip(), text
    return d


def expand(worktree, paths):
    res = []
    for p in paths:
        full = os.path.join(worktree, p)
        if os.path.isdir(full) and not os.path.islink(full):
            for d, dirs, files in os.walk(full):
                dirs[:] = sorted(x for x in dirs if x != "__pycache__")
                for f in sorted(files):
                    res.append(os.path.relpath(os.path.join(d, f), worktree).replace(os.sep, "/"))
        else:
            res.append(p)
    return res


def sha_file(path):
    return rnd.sha256_file(path) if path and os.path.isfile(path) else None


def plan(r, ln, n=1, next_pr=None, offline=False):
    if not next_pr:
        cp = rs.latest_checkpoint(ln.get("handoff_dir") or "")
        # a headless lane has no cp-*: DONE, patches/ and NEXT-PR.md. Without a handoff folder there is nothing beside DONE to read
        # (a bare "NEXT-PR.md" would be looked up in the current directory)
        beside_done = os.path.join(ln["handoff_dir"], "NEXT-PR.md") if ln.get("handoff_dir") else None
        if cp and cp.get("next_pr"):
            next_pr = os.path.join(cp["path"], "NEXT-PR.md")
        elif beside_done and os.path.isfile(beside_done):
            next_pr = beside_done
        else:
            raise rnd.RoundError("lane %s has no NEXT-PR.md in its newest checkpoint or in %s; name the file with --next-pr FILE" % (
                ln["name"], ln.get("handoff_dir") or "its handoff folder"))
    with open(next_pr, encoding="utf-8") as f:
        text = f.read()
    d = resolve_refs(parse(text), os.path.dirname(os.path.abspath(next_pr)))
    if not d["commits"]:
        raise rnd.RoundError("%s lists no commits (lines like 1. `message` then git add PATH ...)" % next_pr)
    if not 1 <= n <= len(d["commits"]):
        raise rnd.RoundError("--commit %d: %s has %d commit(s)" % (n, next_pr, len(d["commits"])))
    if d["errors"]:  # never a plan from a list that was only partly understood
        raise rnd.RoundError("REFUSED: cannot read %s: %s" % (next_pr, "; ".join(d["errors"][:5])))
    c = d["commits"][n - 1]
    if d["branch"] and d["branch"] != ln["branch"]:
        raise rnd.RoundError("NEXT-PR.md names branch %s, but lane %s is on %s" % (d["branch"], ln["name"], ln["branch"]))
    paths = expand(ln["worktree"], c["paths"])
    try:
        pv = wtpr.preview(ln["worktree"], paths, d["commits"][0]["message"], d["body"], c["full_message"], ln["branch"],
                          r.get("base_branch") or "main", "origin", offline)
    except wtpr.PlanError as e:
        raise rnd.RoundError("wtpr: %s" % e)
    cpdir = os.path.dirname(next_pr)
    qlog = os.path.join(ln.get("work_dir") or "", "queue.log")
    pv.update({"task": "%s/%s#%d" % (r["round"], ln["name"], n), "round": r["round"], "lane": ln["name"], "commit": n,
               "commits": len(d["commits"]), "next_pr": {"path": next_pr, "sha256": rnd.sha256_bytes(text.encode("utf-8"))},
               "handoff_sha256": sha_file(os.path.join(cpdir, "HANDOFF.md")), "queue_sha256": sha_file(qlog)})
    return pv


def main(a, r, out):
    ln = rnd.lane(r, a.lane)
    pv = plan(r, ln, a.commit, a.next_pr, a.offline)
    print(wtpr.render(pv), file=out)
    print("  task %s (commit %d of %d)  next_pr %s  handoff %s  queue %s" % (
        pv["task"], pv["commit"], pv["commits"], pv["next_pr"]["sha256"][:12], (pv["handoff_sha256"] or "-")[:12],
        (pv["queue_sha256"] or "-")[:12]), file=out)
    if a.out:
        if os.path.exists(a.out):
            raise rnd.RoundError("%s exists; a plan file is never overwritten" % a.out)
        data = json.dumps(pv, indent=1, sort_keys=True).encode("utf-8")
        fd = os.open(a.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        print("  plan written: %s (sha256 %s). Publishing is the owner's: pai worktree publish %s --expect-plan %s --yes "
              "--draft" % (a.out, hashlib.sha256(data).hexdigest(), a.out, hashlib.sha256(data).hexdigest()[:16]), file=out)
    return 1 if pv.get("problems") else 0
