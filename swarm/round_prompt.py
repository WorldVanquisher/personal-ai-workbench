#!/usr/bin/env python3
"""A lane's worker prompt and work queue (NIGHT-20261130, cold start A12: P1, P2, P3).

    pai round prompt render LANE [--write] [--print] [--round-file ROUND.json] [--allow-conflicts]

The worker prompt of a lane is rendered in one step, never assembled by hand:

  - a round opened with a round prompt note (`pai round new --prompt`): that note, split and filled as before;
  - else the library's `worker-base` (the project's copy in <vault>/PAI/prompts when it is there, else the packaged
    one) followed by the lane part generated from the lane's definition in LANES.toml (goal, items, queue, files,
    checks, this round's rules, how to finish), plus the mastermind's own text for the lane when
    <vault>/Agent Inbox/<ROUND>/_prompt/<lane>.md exists.

Placeholders are `{{NAME}}` (capitals, digits, _). In the library's text and in the mastermind's text every known one
is filled; one without a value is refused. Other braces are left exactly as written (`${{ matrix.os }}`, `{{ x }}`,
`\\{{NAME}}` renders as `{{NAME}}`), so nobody has to escape code by hand.

The prompt is also checked together with the lane's L2 for one rule stated two ways: base commit, worktree, branch,
work and handoff folder, lane name; whether git may be run, whether the worker may commit, whether it asks the
owner; and explicit lines `- rule KEY: VALUE`. A conflict refuses the write (--allow-conflicts overrides, when the
check is wrong). Preview unless --write: the write puts the file where ROUND.json says (prompt_file) and records its
sha256, which is what the owner confirms before the launch.

`pai round new` renders the same prompt for every defined lane and creates its work queue (<work_dir>/queue, one item
per LANES.toml item, a checkpoint every 10 items; titles from INTAKE.md or the lane text when they list the IDs).
Standard library only; no agent, no network.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if ROOT not in sys.path:
    sys.path.append(ROOT)

import lane_l2  # noqa: E402
import round as rnd  # noqa: E402

BLOCK = 10  # items per checkpoint (lane.md)
EXTRA_DIR = "_prompt"
REVIEW_TEMPLATE = "review-lane.md"  # the task book of a review lane (swarm/lane_l2.py, review = true)
# a real placeholder: not `${{ ...`, not `\{{NAME}}`
PLACEHOLDER = re.compile(r"(?<![\\$])\{\{([A-Z][A-Z0-9_]*)\}\}")
ESCAPED = re.compile(r"\\(\{\{[A-Za-z0-9_ ]*\}\})")
GIT_BASE_RULE = "只读的 git 命令和测试里用到的 git 可以用。"
GIT_NONE_RULE = "任何 git、gh 命令都不运行（测试脚本内部自己调用 git 不算你运行）。"


def _core():
    from pai import promptlib, workqueue
    return promptlib, workqueue


def queue_path(ln):
    return ln.get("queue") or os.path.join(ln["work_dir"], "queue")


# -- items and the queue ----------------------------------------------------------------------
def extra_path(r, name):
    return os.path.join(r["state_dir"], EXTRA_DIR, name + ".md")


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as e:
        raise rnd.RoundError("cannot read %s: %s" % (path, e))


def item_titles(r, ln):
    """{id: title} for the lane's items, from the mastermind's lane text, then INTAKE.md: a line `ID title`
    (`- ID: title`, `ID. title`) or a table row `| ID | title |`. The first one wins."""
    _, workqueue = _core()
    ids = lane_l2.item_ids(ln.get("def") or {})
    found = {}
    row = re.compile(r"^\|\s*`?(" + workqueue.ID + r")`?\s*\|\s*([^|]+?)\s*\|")
    line_re = re.compile(r"^\s*(?:[-*+]\s+)?(?:\[[ xX]\]\s+)?(?:\*\*)?`?(" + workqueue.ID + r")`?(?:\*\*)?\s*[.:：)]?\s+(.+?)\s*$")
    for path in (extra_path(r, ln["name"]), os.path.join(r["state_dir"], "INTAKE.md")):
        for line in (_read(path) or "").splitlines():
            m = row.match(line) or line_re.match(line)
            if m and m.group(1) in ids and not m.group(1) in found and not m.group(2).startswith(".."):
                found[m.group(1)] = m.group(2)
    return found


def queue_plan(r, ln):
    """{"path", "state": create | exists | differs | none, "items", "checkpoints", "titled", "why"}; reads only."""
    _, workqueue = _core()
    ids = lane_l2.item_ids(ln.get("def") or {})
    path = queue_path(ln)
    titles = item_titles(r, ln)
    items = [{"id": i, "title": titles.get(i) or "(%s: see the lane prompt and INTAKE.md)" % i} for i in ids]
    marks = [ids[k] for k in range(BLOCK - 1, len(ids), BLOCK)]
    if ids and (not marks or marks[-1] != ids[-1]):
        marks.append(ids[-1])
    out = {"path": path, "items": items, "checkpoints": marks, "titled": len(titles), "state": "create", "why": ""}
    if not ids:
        return dict(out, state="none", why="the lane lists no items")
    if os.path.exists(path):
        try:
            have = [i["id"] for i in workqueue.load(path)["items"]]
        except workqueue.QueueError as e:
            return dict(out, state="differs", why=str(e))
        missing = [i for i in ids if i not in have]
        if missing:
            return dict(out, state="differs", why="it lacks %s (add them: pai queue add %s ...); it is never rewritten"
                        % (", ".join(missing[:5]), path))
        return dict(out, state="exists", why="left alone")
    return out


def queue_write(plan, name):
    _, workqueue = _core()
    os.makedirs(os.path.dirname(plan["path"]), exist_ok=True)
    doc = {"format": workqueue.FORMAT, "version": workqueue.VERSION, "name": name, "items": plan["items"],
           "checkpoints": plan["checkpoints"]}
    fd = os.open(plan["path"], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, indent=2, ensure_ascii=False)
        f.write("\n")
    workqueue.load(plan["path"])  # the reader every command uses accepts it


# -- the prompt -------------------------------------------------------------------------------
def fill(text, values, missing):
    def one(m):
        if m.group(1) in values:
            return values[m.group(1)]
        missing.add("{{%s}}" % m.group(1))
        return m.group(0)
    return ESCAPED.sub(r"\1", PLACEHOLDER.sub(one, text))


def lane_values(r, ln):
    repo_url = rnd.repo_label(r.get("origin_url"), r.get("github"))
    values = {"PROJECT": r["project"], "RUN_ID": r["round"], "BASE_SHA": r["base_sha"], "VAULT": r["vault"],
              "WORKTREE_ROOT": r["trusted_root"], "WORK": r["work_root"],
              "HANDOFF_ROOT": os.path.join(r["vault"], rnd.INBOX), "REPO_URL": repo_url, "LANE": ln["name"],
              "WORKTREE": ln["worktree"], "BRANCH": ln["branch"], "WORK_DIR": ln["work_dir"]}
    of = (ln.get("def") or {}).get("review_of")
    if of:  # the review template's own placeholders
        other = next((x for x in r["lanes"] if x["name"] == of.get("lane")), None)
        values.update(REVIEWED_LANE=of.get("lane") or "?", REVIEWED_ITEMS=of.get("items") or "?",
                      REVIEWED_HANDOFF=(other or {}).get("handoff_dir") or os.path.join(r["state_dir"], of.get("lane") or "?"),
                      REVIEW_INPUT=os.path.join(ln["work_dir"], "input"), HANDOFF_DIR=ln["handoff_dir"])
    values.update(r.get("set") or {})
    return values


def library_dir(r):
    """The folder the worker prompt comes from: the project's installed copy, else the packaged library."""
    promptlib, _ = _core()
    own = os.path.join(r["vault"], "PAI", "prompts")
    return own if os.path.isfile(os.path.join(own, "worker-base.md")) else promptlib.PACKAGED


def _lane_code(d):
    return (d.get("prefix") or "").rsplit("-", 1)[-1]


def review_section(r, ln, library):
    """The task book of a review lane (`review = true` on the lane it reviews): the lane's own `review_template`, else the
    built-in `review-lane.md` from the library (the project's copy when it has one, else the packaged one)."""
    promptlib, _ = _core()
    d = ln["def"]
    path = d.get("review_template")
    if not path:
        path = os.path.join(library, REVIEW_TEMPLATE)
        if not os.path.isfile(path):
            path = os.path.join(promptlib.PACKAGED, REVIEW_TEMPLATE)
    try:
        p = promptlib.read(path)
    except promptlib.PromptError as e:
        raise rnd.RoundError("the review template: %s" % e)
    return p.full()


def lane_section(r, ln, library):
    """The lane part of the worker prompt, generated from the lane's definition."""
    d = ln["def"]
    if d.get("review_of"):
        text = review_section(r, ln, library)
        head = ["## 线名：%s。线缩写：%s。" % (ln["name"], _lane_code(d)), "", "### 本线目标", (d.get("goal") or "").strip(), "",
                "### 本线的文件", "- 复核线：只写 %s 和 %s；仓库和别的线的目录只读。" % (ln["handoff_dir"], ln["work_dir"]), "",
                "### 开工要读的文件", "- AGENTS.md（仓库根目录，有的话），以及 worktree 里本线的 L2（CLAUDE.local.md 或 AGENTS.override.md）", ""]
        return "\n".join(head) + text.rstrip("\n") + "\n"  # the placeholders are filled with the rest of the prompt
    ids = lane_l2.item_ids(d)
    q = queue_path(ln)
    titles = item_titles(r, ln)
    scope = d.get("scope") or {}
    ho = ln["handoff_dir"]
    out = ["## 线名：%s。线缩写：%s。" % (ln["name"], _lane_code(d)), "", "### 本线目标", (d.get("goal") or "").strip(), "",
           "### 条目（共 %d 条，ID 照抄）" % len(ids)]
    for i in ids:
        out.append("- %s%s" % (i, "  " + titles[i] if i in titles else ""))
    intake = os.path.join(r["state_dir"], "INTAKE.md")
    if len(titles) < len(ids) and os.path.isfile(intake):
        out.append("没写标题的条目，内容见 %s。" % intake)
    out += ["queue（pai round new 已建好）：%s；看下一条：pai queue next %s" % (q, q), "", "### 本线的文件"]
    if scope.get("write"):
        out.append("- 可以改：%s" % "、".join(scope["write"]))
    if scope.get("append_only"):
        out.append("- 单行追加（只加自己的行）：%s" % "、".join(scope["append_only"]))
    if scope.get("read"):
        out.append("- 只读参考：%s" % "、".join(scope["read"]))
    out.append("- 其余只读。范围外要改的内容：写成 patch 放进 %s/proposals/，并在交接里告诉 mastermind。" % ho)
    out += ["", "### 开工要读的文件", "- AGENTS.md（仓库根目录，有的话），以及 worktree 里本线的 L2（CLAUDE.local.md 或 AGENTS.override.md）"]
    for name in ("INTAKE.md", "DECISIONS.md"):
        p = os.path.join(r["state_dir"], name)
        if os.path.isfile(p):
            out.append("- %s" % p)
    out.append("- 写法文件在 %s：checkpoint.md、next-pr.md、decision-sheet.md、restart.md" % library)
    if d.get("checks"):
        out += ["", "### 检查（每个 checkpoint 前都跑）"]
        out += ["- %s：`%s`" % (c[0], c[1]) for c in d["checks"]]
    if d.get("overrides"):
        out += ["", "### 本轮规则"]
        out += ["- %s" % x for x in d["overrides"]]
    extra = _read(extra_path(r, ln["name"]))
    if extra and extra.strip():
        out += ["", "### mastermind 的补充说明", extra.strip()]
    last = ids[-1] if ids else "?"
    out += ["", "### 封存和收尾",
            "- 每个 Block 结束：在 %s 下的草稿夹里写 HANDOFF.md 和 NEXT-PR.md，然后 pai handoff seal %s <草稿夹/HANDOFF.md> "
            "--queue %s 。" % (ln["work_dir"], r["project"], q),
            "- 做完 %s 之后，如果全部条目都是 done、prototype、blocked 或 owner-only，就在同一个会话里接着封存 cp-final，"
            "封存完才结束；不要停在最后一个 Block 的 checkpoint 上。" % last]
    return "\n".join(out) + "\n"


def render_lane(r, ln, l2=True):
    """{"text", "missing", "conflicts", "source"} of the lane's worker prompt, from ROUND.json's record; reads only."""
    promptlib, _ = _core()
    values = lane_values(r, ln)
    missing = set()
    note = (r.get("prompt") or {}).get("file")
    if note:
        raw = _read(note)
        if raw is None:
            raise rnd.RoundError("the round prompt note %s is missing" % note)
        parts = rnd.lane_prompts(raw, r["project"])
        if ln["name"] not in parts:
            raise rnd.RoundError("the round prompt note %s has no part for lane %s (it has: %s)" % (
                note, ln["name"], ", ".join(parts)))
        text, m = rnd.render(parts[ln["name"]], values)
        missing.update(m)
        source = {"kind": "note", "file": note, "sha256": rnd.sha256_bytes(raw.encode("utf-8"))}
    else:
        d = ln.get("def")
        if d is None:
            raise rnd.RoundError("lane %s has no definition: add it to LANES.toml (pai round new ... --lanes LANES.toml "
                                 "--write), or give a round prompt note with --prompt" % ln["name"])
        library = library_dir(r)
        try:
            p = promptlib.read(os.path.join(library, "worker-base.md"))
        except promptlib.PromptError as e:
            raise rnd.RoundError(str(e))
        if p.problems:
            raise rnd.RoundError("%s: %s" % (p.path, "; ".join(p.problems)))
        base = promptlib.MAINTAINER_NOTE_RE.sub("", p.full())
        if d.get("git") == "none":
            if GIT_BASE_RULE not in base:
                raise rnd.RoundError('lane %s has git = "none", but %s no longer has the sentence it replaces (%s): '
                                     "write the rule into that file instead" % (ln["name"], p.path, GIT_BASE_RULE))
            base = base.replace(GIT_BASE_RULE, GIT_NONE_RULE)
        lane_text = lane_section(r, ln, library)
        text = fill(base, values, missing).rstrip("\n") + "\n\n" + fill(lane_text, values, missing)
        source = {"kind": "library", "file": p.path, "version": p.rev, "sha256": promptlib.sha256(p.body)}
    l2_text = ""
    if l2 and ln.get("def") is not None:
        try:
            split = lane_l2.repo_split(ln.get("worktree")) if os.path.isdir(ln.get("worktree") or "") else None
            l2_text = lane_l2.render_body(r, ln, ln["def"], lane_l2._contracts(ln["def"], split))[0]
        except lane_l2.L2Error as e:
            raise rnd.RoundError(str(e))
    return {"text": text, "missing": sorted(missing), "conflicts": conflicts([("prompt", text), ("L2", l2_text)]),
            "source": source}


# -- one rule, two values ---------------------------------------------------------------------
FIELDS = (  # (key, pattern with one group: the value)
    ("base commit", r"(?:^|\n)\s*(?:[-*]\s*)?基线\s*[:：]\s*`?([0-9a-fA-F]{7,40})"),
    ("base commit", r"[Bb]ranch `[^`\n]*`, base `([0-9a-f]{7,40})`"),
    ("worktree", r"(?:^|\n)\s*(?:[-*]\s*)?worktree\s*[:：]\s*`?(/[^，,。；;\s`<]+)"),
    ("branch", r"(?:^|\n)[^\n]*?[，,]\s*分支\s*[:：]?\s*`?([A-Za-z0-9._/-]*/[A-Za-z0-9._/-]+)"),
    ("branch", r"(?:^|\n)\s*(?:[-*]\s*)?(?:分支\s*[:：]?|[Bb]ranch:?)\s*`?([A-Za-z0-9._-]+/[A-Za-z0-9._/-]+)"),
    ("work folder", r"(?:^|\n)\s*(?:[-*]\s*)?工作目录\s*[:：]\s*`?(/[^，,。；;\s`<]+)"),
    ("handoff folder", r"交接目录\s*[:：]\s*`?(/[^，,。；;`<\n]+)"),
    ("lane name", r"线名[ ：:]+`?([A-Za-z0-9_-]+)`?"),
)
ONE_VERB = r"(?!\s*(?:push|pull|fetch|commit|add|reset|checkout|switch|restore|merge|rebase|stash|clean|tag|branch|rm|mv)\b)"
NOT_ZH = r"(?<!不)(?<!不要)(?<!不得)(?<!不能)(?<!别)"
CHOICES = {  # key: {value: pattern}; two values of one key in the same prompt contradict each other
    # ONE_VERB: "never run git push" bans one command, which agrees with "read-only git is fine"
    "git commands": {
        "none may be run": r"(?:任何|一切)[^。\n]{0,12}\bgit\b" + ONE_VERB + r"[^。\n]{0,16}(?:不运行|不跑|不能运行|不执行|禁止)"
                           r"|(?:不运行|不跑|不执行|禁止运行|禁止使用)(?:任何)?[^。\n]{0,4}\bgit\b" + ONE_VERB +
                           r"|\b[Nn]ever (?:run|use) (?:any )?git\b" + ONE_VERB +
                           r"|\b(?:[Rr]un )?[Nn]o git commands\b"
                           r"|\b[Dd]o not (?:run|use) (?:any )?git\b" + ONE_VERB,
        "read-only ones may be run": r"只读的?\s*git\s*命令[^。\n]{0,24}(?:可以|允许)|(?:可以|允许)[^。\n]{0,8}只读的?\s*git"
                                     r"|\b[Rr]ead-only git\b[^.\n]{0,40}\b(?:allowed|may|can|fine)\b|\bmay run read-only git\b",
    },
    "commit": {
        "the worker does not commit": r"不\s*commit\b|不提交代码|\b(?:[Nn]ever|[Dd]o not) commit\b",
        "the worker commits": r"(?<!不)(?<!不要)(?:可以|需要|必须|请)\s*(?:git )?commit\b|\b(?:[Yy]ou (?:may|should|must)) commit\b",
    },
    "asking the owner": {
        "the worker never asks": r"不向\s*owner\s*提问|不问\s*owner|\b(?:[Dd]o not|[Nn]ever) ask the owner\b",
        "the worker asks the owner": NOT_ZH + r"(?:问\s*owner|向\s*owner\s*(?:提问|请示|询问)|等\s*owner\s*(?:回答|答复|确认后))"
                                     r"|(?<![Nn]ot )(?<![Nn]ever )(?<![Dd]on't )\b[Aa]sk the owner\b",
    },
}
RULE_LINE = re.compile(r"^\s*[-*]\s+(?:rule|规则)\s+([A-Za-z0-9_.-]+)\s*[:：=]\s*(.+?)\s*$", re.M | re.I)


def _line_of(text, pos):
    start = text.rfind("\n", 0, pos + 1) + 1
    end = text.find("\n", pos + 1)
    return text[start:end if end >= 0 else len(text)].strip()[:100]


def _same(key, a, b):
    if key == "base commit":
        return a.lower().startswith(b.lower()) or b.lower().startswith(a.lower())
    return a.rstrip("/") == b.rstrip("/")


def conflicts(sources):
    """[text] for every rule key that has two values in [(label, text)]."""
    seen = {}  # key -> [(value, "label: line")]
    for label, text in sources:
        for key, pat in FIELDS:
            for m in re.finditer(pat, text):
                seen.setdefault(key, []).append((m.group(1), "%s: %s" % (label, _line_of(text, m.start(1)))))
        for key, values in CHOICES.items():
            for value, pat in values.items():
                for m in re.finditer(pat, text):
                    seen.setdefault(key, []).append((value, "%s: %s" % (label, _line_of(text, m.start()))))
        for m in RULE_LINE.finditer(text):
            seen.setdefault("rule " + m.group(1).lower(), []).append(
                (m.group(2), "%s: %s" % (label, _line_of(text, m.start(1)))))
    out = []
    for key, found in seen.items():
        distinct = []
        for value, where in found:
            if not any(_same(key, value, v) for v, _ in distinct):
                distinct.append((value, where))
        if len(distinct) > 1:
            out.append("%s has %d values: %s" % (key, len(distinct), "  |  ".join(
                "%s (%s)" % (v, w) for v, w in distinct)))
    return out


# -- command ----------------------------------------------------------------------------------
def prompt_file(r, ln):
    return ln.get("prompt_file") or os.path.join(r["work_root"], "prompts", ln["name"] + ".txt")


def main(a, r, out):
    """pai round prompt render LANE."""
    ln = rnd.lane(r, a.lane)
    res = render_lane(r, ln)
    text, path = res["text"], prompt_file(r, ln)
    sha = rnd.sha256_bytes(text.encode("utf-8"))
    old = ln.get("prompt_sha256")
    refused = bool(res["missing"]) or bool(res["conflicts"] and not a.allow_conflicts)
    if a.print:
        out.write(text)
    log = lambda s: print(s, file=sys.stderr if a.print else out)  # noqa: E731  --print: stdout is the prompt alone
    log("pai round prompt render %s%s" % (a.lane, "" if a.write else "  (preview: add --write)"))
    log("  source   %s %s" % (res["source"]["kind"], res["source"]["file"]))
    log("  file     %s" % path)
    log("  sha256   %s  (%d lines)" % (sha, text.count("\n")))
    for m in res["missing"]:
        log("  REFUSED: unfilled placeholder %s (fill it, or write \\%s when the text only talks about it)" % (m, m))
    for c in res["conflicts"]:
        log("  %s %s" % ("ALLOWED conflict:" if a.allow_conflicts else "REFUSED: conflict:", c))
    if old and old != sha:
        log("  CHANGED  ROUND.json records %s: the owner confirms the new text before a launch" % old[:16])
    elif old == sha:
        log("  same bytes as ROUND.json records")
    if refused:
        log("  nothing was written")
        return 1
    if not a.write:
        return 0
    rnd.write_atomic(path, text, 0o600)
    ln.update(prompt_file=path, prompt_sha256=sha, prompt_source=res["source"])
    rnd.write_round(r["_path"], r)
    log("  wrote    %s; ROUND.json updated" % path)
    return 0
