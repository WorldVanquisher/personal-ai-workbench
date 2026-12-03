"""pai decide: read and answer a decision sheet (Markdown), approving exactly what was read.

    pai decide list FILE.md [--open] [--json]
    pai decide answer FILE.md ID --sha SHA12 --choice TEXT [--by owner|mastermind --quote WORDS] [--note TEXT] [--write]
    pai decide answer --from-note PAI/decisions/<ROUND>-<ID>.md [--write]   (the owner filled `choice:` in Obsidian)

A decision sheet is any Markdown file whose decisions are checkbox items with a bold ID:

    - [ ] **D4 本轮范围**：用精简版替换 60 条的 R6。
      - 选项：A 精简版；B 60 条
      - 推荐：A
      - 默认：没有回答时按推荐执行
      - 阻塞：R6-RND-001

`list` prints every decision with the sha256 (first 12 hex digits) of its block: the checkbox
line and its indented lines. `answer` needs that sha: if the block changed since it was listed
(a mastermind rewrote the options, someone else answered), nothing is written and the new sha
is shown, so an approval always refers to the text the person saw. Answering ticks the box and
adds one indented line `- 回答：CHOICE（by pai decide, UTC time, by owner[, via web|note]）`; nothing else in the file
changes. In an agent session (CLAUDECODE set) only `--by mastermind --quote "<owner's words>"` is accepted; the
record keeps who answered and the words, and marks words that do not seem to be about the question.
Budget, paid use and everything in manual §6 (commit, push, merge, release, approvals, deleting branches or worktrees,
trust, login, keys, permission rules, /clear; or a sheet's `- 类别：owner`) is never answered by a mastermind or from an
agent session: the owner runs the command in their own terminal and types the ID back, or ticks the box in the sheet.
Preview unless --write; the write is atomic and refused if the file changed while
answering.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time

ITEM_RE = re.compile(r"^(?P<indent>\s*)[-*]\s+\[(?P<mark>[ xX])\]\s+\*\*(?P<id>[A-Za-z][A-Za-z0-9-]*\d+)\b\s*(?P<title>[^*]*)\*\*\s*[:：]?\s*(?P<text>.*)$")
FIELD_RE = re.compile(r"^\s+[-*]\s+(?P<k>[^：:]{1,12})[：:]\s*(?P<v>.*)$")
FIELDS = {"类别": "category", "category": "category", "选项": "options", "options": "options", "推荐": "recommendation", "recommendation": "recommendation",
          "默认": "default", "默认做法": "default", "default": "default", "阻塞": "blocks", "blocks": "blocks",
          "取舍": "tradeoffs", "tradeoffs": "tradeoffs", "回答": "answer", "answer": "answer", "问题": "question"}


AGENT_ENV = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CODEX_SANDBOX")
BY = ("owner", "mastermind")
_via = None  # set by main() around --from-note: round_vault.answer_from_note calls answer() itself


class DecideError(Exception):
    pass


# PFX-008 (cold start P8): what only the owner ticks (budget and paid use, and manual §6). Matched against the
# decision's title, its first line, 问题 and 类别; a sheet may force it with `- 类别：owner` (or budget).
OWNER_ONLY = (
    ("budget or paid use", r"预算|额度|付费|花费|开销|花钱|美元|\bbudget\b|\bpaid\b|\bspend(ing)?\b|\bUSD\b|\$\s?\d"),
    ("commit, push, merge, release or deploy", r"\bcommit\b|提交代码|\bpush\b|合并|\bmerge\b|发布|打\s?tag|部署|\bdeploy\b"
                                               r"|\bpublish\b|\brelease\b(?![\w.-])"),
    ("approving a handoff or a PR plan", r"approved:\s*true|批准\s*PR|批准交接|PR\s?计划"),
    ("deleting a branch or a worktree", r"(删除|删掉).{0,12}(分支|worktree)|\bdelete\b.{0,24}\b(branch(es)?|worktrees?)\b"),
    ("trust, login, keys, permission rules or /clear", r"信任(提示|框)|\btrust (prompt|dialog)\b|放行规则|\bpermission rules?\b"
                                                       r"|输入\s?(API\s?)?key|API\s?key|代.{0,4}登录|/clear\b"),
)
OWNER_CATEGORY = r"owner|§\s?6|budget|paid|预算|付费|人批|必须由人"
DELEGATION = r"按(你的)?推荐|照推荐|按默认|照默认|\brecommend|\bdefault"
# words every sheet and every delegation uses: sharing them says nothing about the question
FILLER = {"需要", "决定", "决策", "策单", "推荐", "做法", "默认", "按推", "记进", "是否", "选项", "问题", "现状", "维持",
          "这个", "一个", "一条", "不做", "可以", "我定", "的按", "我用", "这台", "the", "and", "for", "with", "this",
          "that", "log", "coordinator", "claude", "lane", "worker", "worktree", "prompt", "round", "pai", "agent"}
UNFIT_NOTE = "引文可能和这条决策对不上，请 owner 复核"


def owner_only(d):
    """The §6 category of decision D (a parsed item), or None when a mastermind may answer it on the owner's word."""
    f = d.get("fields") or {}
    if re.search(OWNER_CATEGORY, f.get("category") or "", re.I):
        return "the sheet says %s" % f["category"]
    text = "\n".join(x for x in (d.get("title"), d.get("text"), f.get("question"), f.get("category")) if x)
    return next((what for what, pat in OWNER_ONLY if re.search(pat, text, re.I)), None)


def _tokens(text):
    out = {w for w in re.findall(r"[a-z][a-z0-9_.-]{2,}", (text or "").lower())}
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text or ""):
        out |= {run[i:i + 2] for i in range(len(run) - 1)}
    return out - FILLER


def quote_fits(quote, d, choice):
    """A rough check that the owner's words are about this decision: they name it, name the choice, delegate to the
    recommendation that was chosen, or share two words with the question or its options. It reads words, not meaning."""
    f = d.get("fields") or {}
    if re.search(r"(?<![A-Za-z0-9-])%s(?![0-9])" % re.escape(d["id"]), quote):
        return True
    letter = re.match(r"\s*([A-D])(?![A-Za-z])", choice)
    if letter and re.search(r"(?<![A-Za-z-])%s(?![A-Za-z-])" % letter.group(1), quote):
        return True
    if re.search(DELEGATION, quote, re.I):
        rec = (f.get("recommendation") or f.get("default") or "").strip()
        first = re.match(r"([A-D])(?![A-Za-z])", rec)
        if (letter and first and letter.group(1) == first.group(1)) or (rec and rec.startswith(choice.strip())):
            return True
        return False
    about = " ".join(x for x in (d.get("title"), d.get("text"), f.get("question"), f.get("options")) if x)
    return len(_tokens(quote) & _tokens(about)) >= 2


_confirm = None  # set by main(): asks the owner at the terminal before an owner-only answer is written


def in_agent_session(env=None):
    env = os.environ if env is None else env
    return any(env.get(k) for k in AGENT_ENV)


def check_by(by, quote, env=None):
    """F14: who answers. In an agent session only `--by mastermind --quote "<owner's words>"` is accepted."""
    by = by or "owner"
    if by not in BY:
        raise DecideError("--by is owner or mastermind, not %r" % by)
    quote = (quote or "").strip()
    if "\n" in quote:
        raise DecideError("--quote must be one line")
    if by == "mastermind" and not quote:
        raise DecideError("--by mastermind needs --quote \"<the owner's words>\": a mastermind answers only what the "
                          "owner said, and the record keeps the words")
    if by == "owner" and quote:
        raise DecideError("--quote goes with --by mastermind; the owner answers in their own name")
    if in_agent_session(env) and by != "mastermind":
        raise DecideError("REFUSED: this looks like an agent session (%s is set). An agent does not answer as the owner: "
                          "use --by mastermind --quote \"<the owner's words>\", or have the owner answer on the "
                          "page or in the Obsidian decision note" % "/".join(k for k in AGENT_ENV if (env or os.environ).get(k)))
    return by, quote


def block_sha(lines):
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def parse(text):
    """[{id, title, text, answered, line, end, sha, fields}] in file order."""
    lines = text.split("\n")
    out, i = [], 0
    while i < len(lines):
        m = ITEM_RE.match(lines[i])
        if not m:
            i += 1
            continue
        indent = len(m.group("indent"))
        j = i + 1
        while j < len(lines) and lines[j].strip() and (len(lines[j]) - len(lines[j].lstrip())) > indent:
            j += 1
        block = lines[i:j]
        fields = {}
        for l in block[1:]:
            f = FIELD_RE.match(l)
            if f and f.group("k").strip().lower() in FIELDS:
                fields[FIELDS[f.group("k").strip().lower()]] = f.group("v").strip()
        out.append({"id": m.group("id"), "title": m.group("title").strip(), "text": m.group("text").strip(),
                    "answered": m.group("mark") != " ", "line": i + 1, "end": j, "sha": block_sha(block),
                    "fields": fields})
        i = j
    return out


def read(path):
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        raise DecideError("cannot read %s: %s" % (path, e))
    try:
        return data, data.decode("utf-8")
    except UnicodeDecodeError:
        raise DecideError("%s is not UTF-8 text" % path)


def open_items(path):
    """Unanswered decisions of a sheet; [] when the file does not exist."""
    if not os.path.isfile(path):
        return []
    return [d for d in parse(read(path)[1]) if not d["answered"]]


def answer(path, did, sha, choice, note=None, write=False, at=None, by="owner", quote=None, via=None):
    """(new text, decision). Raises DecideError (nothing written) on any mismatch."""
    if not choice or "\n" in choice or (note and "\n" in note):
        raise DecideError("--choice (and --note) must be one non-empty line")
    if not re.fullmatch(r"[0-9a-f]{12,64}", sha or ""):
        raise DecideError("--sha needs the 12+ hex digits `pai decide list` showed for %s" % did)
    data, text = read(path)
    items = [d for d in parse(text) if d["id"] == did]
    if not items:
        raise DecideError("%s has no decision %s" % (path, did))
    if len(items) > 1:
        raise DecideError("%s has %d decisions with id %s; make the ids unique first" % (path, len(items), did))
    d = items[0]
    if not d["sha"].startswith(sha):
        raise DecideError("MISMATCH: %s changed since you read it (now %s, you approved %s). Read it again with "
                          "pai decide list; nothing was written" % (did, d["sha"][:12], sha[:12]))
    if d["answered"]:
        raise DecideError("REFUSED: %s is already answered%s" % (did, " (%s)" % d["fields"]["answer"]
                                                                  if d["fields"].get("answer") else ""))
    what = owner_only(d)
    if what:
        if by != "owner":
            raise DecideError("REFUSED: %s is for the owner to decide (%s): only the owner ticks it, a quote does not. The owner "
                              "runs, in their own terminal:  pai decide answer %s %s --sha %s --choice %s --write   or ticks "
                              "the box in the sheet. Nothing was written" % (did, what, path, did, d["sha"][:12], "CHOICE"))
        if in_agent_session():
            raise DecideError("REFUSED: %s is for the owner to decide (%s) and this is an agent session: the owner answers "
                              "in their own terminal or ticks the box in the sheet. Nothing was written" % (did, what))
        if write and _confirm is not None:
            _confirm(did, what, choice)
    lines = text.split("\n")
    first = lines[d["line"] - 1]
    lines[d["line"] - 1] = re.sub(r"\[ \]", "[x]", first, count=1)
    indent = re.match(r"^\s*", first).group(0) + "  "
    stamp = at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    who = ", by %s" % by + (", via %s" % (via or _via) if (via or _via) else "")
    if by == "mastermind":
        if not (quote or "").strip() or "\n" in quote:
            raise DecideError("--by mastermind needs the owner's words as one line (--quote)")
        who += "；owner said: “%s”" % quote.strip().replace("”", "\"")
        if not quote_fits(quote.strip(), d, choice):
            who += "；%s" % UNFIT_NOTE
    lines.insert(d["end"], "%s- 回答：%s（by pai decide, %s%s%s）" % (indent, choice, stamp, who, "；" + note if note else ""))
    new = "\n".join(lines)
    if write:
        _, now = read(path)
        if now != text:
            raise DecideError("MISMATCH: %s changed while answering; nothing was written" % path)
        tmp = "%s.%d.tmp" % (path, os.getpid())
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(new)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    return new, d


def render_list(items):
    out = []
    for d in items:
        out.append("%s %-6s sha %s  %s%s" % ("[x]" if d["answered"] else "[ ]", d["id"], d["sha"][:12], d["title"],
                                             "：" + d["text"] if d["text"] else ""))
        what = owner_only(d)
        if what and not d["answered"]:
            out.append("             owner only: %s" % what)
        for k in ("options", "recommendation", "default", "blocks", "answer"):
            if d["fields"].get(k):
                out.append("             %s: %s" % (k, d["fields"][k]))
    return "\n".join(out) or "(no decisions)"


def _ask_owner(did, what, choice):
    """The explicit owner tick on the command line: a terminal, and the decision's ID typed back."""
    if not sys.stdin.isatty():
        raise DecideError("REFUSED: %s (%s) needs the owner at a terminal to confirm; there is none here. The owner runs "
                          "this command in a terminal, or ticks the box in the sheet. Nothing was written" % (did, what))
    print("%s is yours to decide (%s). Choice: %s\nType %s to confirm: " % (did, what, choice, did), end="",
          file=sys.stderr, flush=True)
    if sys.stdin.readline().strip() != did:
        raise DecideError("REFUSED: not confirmed; nothing was written")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pai decide", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list")
    ls.add_argument("file")
    ls.add_argument("--open", action="store_true", help="only unanswered decisions")
    ls.add_argument("--json", action="store_true")
    an = sub.add_parser("answer", help="FILE ID --sha SHA --choice TEXT, or --note PATH (a PAI decision note in the "
                        "vault whose `choice:` the owner filled)")
    an.add_argument("file", nargs="?")
    an.add_argument("id", nargs="?")
    an.add_argument("--sha", help="the sha `pai decide list` showed (12+ hex digits)")
    an.add_argument("--choice")
    an.add_argument("--from-note", "--decision-note", dest="from_note", metavar="PATH",
                    help="answer from PAI/decisions/<ROUND>-<ID>.md: its choice, checked against the sha it was made from")
    an.add_argument("--note")
    an.add_argument("--by", choices=BY, help="who answers (default owner; in an agent session it must be mastermind)")
    an.add_argument("--quote", help="with --by mastermind: the owner's words, kept in the record")
    an.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    global _confirm
    _confirm = _ask_owner
    try:
        if a.cmd == "list":
            items = parse(read(a.file)[1])
            if a.open:
                items = [d for d in items if not d["answered"]]
            print(json.dumps(items, indent=1, ensure_ascii=False) if a.json else render_list(items))
            return 0
        if a.from_note:
            if a.file or a.id or a.sha or a.choice:
                raise DecideError("--from-note takes the choice and sha from the note; give no FILE, ID, --sha or --choice")
            if a.by or a.quote:
                raise DecideError("--from-note is the owner's own answer; --by and --quote do not apply")
            import round_vault
            global _via
            _via = "note"
            try:
                round_vault.answer_from_note(a.from_note, a.write)
            finally:
                _via = None
            return 0
        if not (a.file and a.id and a.sha and a.choice):
            raise DecideError("answer needs FILE ID --sha SHA --choice TEXT, or --from-note PATH")
        by, quote = check_by(a.by, a.quote)
        new, d = answer(a.file, a.id, a.sha, a.choice, a.note, a.write, by=by, quote=quote)
        added = new.split("\n")[d["end"]]
        print("%s %s: [x] and\n%s" % ("answered" if a.write else "preview (add --write):", d["id"], added))
        if UNFIT_NOTE in added:
            print("WARNING: the quote does not seem to be about %s; the record says so. Ask the owner, or answer only what "
                  "their words cover" % d["id"], file=sys.stderr)
        return 0
    except DecideError as e:
        print("pai decide: %s" % e, file=sys.stderr)
        return 1 if str(e).startswith(("MISMATCH", "REFUSED")) else 2
    finally:
        _confirm = None


if __name__ == "__main__":
    sys.exit(main())
