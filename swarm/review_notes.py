"""Developer notes on handoffs and the boss view of a round (R7-INB-026/027, docs/REVIEW-NOTES.md).

    boss(round_rec, pending)      one row per lane: done? can I accept it? what do I do?  (derived, never stored)
    notes(state_dir, dir=None)    the notes written so far, newest last
    write_note(state_dir, dir, expect_sha, text, ...)    one new Markdown file; the sealed handoff is never touched
    write_round_note(state_dir, text, ...)               a note on the round as a whole (`_notes/_round/round/`)
    withdraw(state_dir, note_id, ...)                    one appended line; the note file stays as written
    `pai agents notes add|list|draft|done|withdraw`      the same from the command line

A note is `<round folder>/_notes/<lane>/<checkpoint>/<UTC stamp>-<n>.md`: front matter (format pai-review-note/1) and
free text, written once with O_EXCL and fsync, never edited or deleted: a wrong note is withdrawn (a line in the lane's
USED.jsonl), and a corrected one is a new file that names the one it replaces. The `_` folder is invisible to the lane scans (they accept
names that start with a letter or digit). A note carries the sealed_sha256 of the handoff it was written against and is
refused when the handoff is not that one any more. Standard library only.
"""
import json
import os
import re
import shlex
import time

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
REF = re.compile(r"[A-Za-z0-9._/-]{0,64}\Z")
SHA = re.compile(r"[0-9a-f]{12,64}\Z")
MAX_TEXT = 4000
FORMAT = "pai-review-note/1"
AUTHORS = ("owner", "mastermind")
ROUND_LANE, ROUND_CP = "_round", "round"  # a note on the whole round: no lane (a lane name cannot start with _), no handoff
WITHDRAWN = "withdrawn"  # the `in` of a withdrawn note's USED.jsonl line: an older PAI reads it as used, never as open
TOTALS = re.compile(r"^Totals:.*?\bdone (\d+)\b.*?\((\d+) items?\)", re.M)
TODO = re.compile(r"\b(todo|doing|blocked|owner-only|prototype) (\d+)")


class NoteError(Exception):
    def __init__(self, status, msg):
        Exception.__init__(self, msg)
        self.status = status


def _handoff():
    import agents_inbox
    return agents_inbox._handoff()


def split_dir(d):
    """(lane, checkpoint) of "lane/cp-X"; NoteError 400 otherwise."""
    h = _handoff()
    parts = str(d or "").split("/")
    if len(parts) != 2 or not NAME.match(parts[0]) or not h.CHECKPOINT.fullmatch(parts[1]):
        raise NoteError(400, "dir is <lane>/<checkpoint> of this round, like inbox/cp-B")
    return parts[0], parts[1]


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return ""


def _front(text):
    fm = {}
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end > 0:
            for line in text[4:end].split("\n"):
                k, _, v = line.partition(":")
                if k and _:
                    fm[k.strip()] = v.split(" #")[0].strip()
            return fm, text[end + 5:].lstrip("\n")
    return fm, text


def _checkpoints(state_dir, lane):
    """[(checkpoint, dir)] of the lane's sealed checkpoints, oldest seal first."""
    h = _handoff()
    ld = os.path.join(state_dir, lane)
    out = []
    if NAME.match(lane) and os.path.isdir(ld) and not os.path.islink(ld):
        for cp in os.listdir(ld):
            cd = os.path.join(ld, cp)
            seal = os.path.join(cd, "SEAL.json")
            if h.CHECKPOINT.fullmatch(cp) and os.path.isfile(seal):
                out.append((os.path.getmtime(seal), cp, cd))
    return [(cp, cd) for _, cp, cd in sorted(out)]


# -- notes ------------------------------------------------------------------------------------
def notes(state_dir, d=None):
    """[{id, lane, checkpoint, target, target_ref, target_sha256, author, at, via, current, text}]; a bad file is skipped."""
    root = os.path.join(state_dir, "_notes")
    pairs = []
    if d:
        pairs.append(split_dir(d))
    elif os.path.isdir(root) and not os.path.islink(root):
        for lane in sorted(os.listdir(root)):
            for cp in sorted(os.listdir(os.path.join(root, lane))) if os.path.isdir(os.path.join(root, lane)) else []:
                pairs.append((lane, cp))
    h = _handoff()
    out = []
    used = {}
    for lane, cp in pairs:
        if lane not in used:
            used[lane] = used_map(state_dir, lane)
    for lane, cp in pairs:
        nd = os.path.join(root, lane, cp)
        whole = (lane, cp) == (ROUND_LANE, ROUND_CP)
        if not (whole or NAME.match(lane) and h.CHECKPOINT.fullmatch(cp)) or not os.path.isdir(nd) or os.path.islink(nd):
            continue
        sha = None
        cd = os.path.join(state_dir, lane, cp)
        if not whole and os.path.isfile(os.path.join(cd, "SEAL.json")):
            sha = h.sealed_state(cd).get("handoff_sha256")
        for fn in sorted(os.listdir(nd)):
            p = os.path.join(nd, fn)
            if not fn.endswith(".md") or os.path.islink(p):
                continue
            fm, body = _front(_read(p))
            if fm.get("format") != FORMAT:
                continue
            mark = used[lane].get((cp, fn[:-3])) or used[lane].get((None, fn[:-3])) or {}
            out.append({"id": "%s/%s/%s" % (lane, cp, fn[:-3]), "lane": lane, "checkpoint": cp, "target": fm.get("target"),
                        "target_ref": fm.get("target_ref") or "", "target_sha256": fm.get("target_sha256"),
                        "author": fm.get("author"), "at": fm.get("at"), "via": fm.get("via"), "quote": _unquote(fm.get("quote")),
                        "current": whole or bool(sha and fm.get("target_sha256") == sha), "text": body.strip(),
                        "used_in": mark.get("in"), "withdrawn": mark.get("withdrawn") is True,
                        "replaced_by": mark.get("replaced_by"), "replaces": fm.get("replaces") or None})
    return sorted(out, key=lambda n: (n["at"] or "", n["id"]))


def _unquote(value):
    """The `quote` line is a JSON string (also valid YAML); a hand-written plain one is taken as it is."""
    if value and value.startswith('"'):
        try:
            return json.loads(value)
        except ValueError:
            pass
    return value or None


def used_map(state_dir, lane):
    """{(checkpoint, note file stem): the USED.jsonl line} of one lane; a torn or foreign line is skipped. Append-only: the
    first line for a note stands. A line written before the checkpoint was recorded has None there: file names repeat across
    checkpoints, so such a line counts for every note of that name, as it did then."""
    out = {}
    path = os.path.join(state_dir, "_notes", lane, "USED.jsonl")
    try:
        with open(path, encoding="utf-8", errors="replace") as f:  # a stray byte spoils its line, not the file
            for raw in f:
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(d, dict) and isinstance(d.get("note"), str):
                    cp = d.get("checkpoint")
                    out.setdefault((cp if isinstance(cp, str) else None, d["note"]), d)
    except OSError:
        pass
    return out


def _checked_text(author, via, target_ref, text):
    if author not in AUTHORS or via not in ("web", "file"):
        raise NoteError(400, "author is owner or mastermind; via is web or file")
    if not REF.match(target_ref or ""):
        raise NoteError(400, "target_ref is an item or proposal id, at most 64 characters")
    text = (text or "").replace("\r\n", "\n").strip()
    if not text:
        raise NoteError(400, "write something: a note cannot be empty")
    if len(text) > MAX_TEXT or "\0" in text:
        raise NoteError(400, "a note is at most %d characters of text" % MAX_TEXT)
    return text


def _new_file(state_dir, lane, cp, fields, text, now, quote=None, replaces=None):
    """Create `_notes/<lane>/<cp>/<stamp>-<n>.md` (O_EXCL, fsync) and return (id, path)."""
    nd = os.path.join(state_dir, "_notes", lane, cp)
    if os.path.islink(os.path.join(state_dir, "_notes")):
        raise NoteError(400, "_notes is a link; refusing")
    for part in (os.path.join(state_dir, "_notes", lane), nd):
        if os.path.islink(part):
            raise NoteError(400, "%s is a link; refusing" % os.path.relpath(part, state_dir))
    os.makedirs(nd, exist_ok=True)
    t = now or time.gmtime()
    fields = [("format", FORMAT), ("round", os.path.basename(os.path.abspath(state_dir)))] + fields
    fields.insert(-1, ("at", time.strftime("%Y-%m-%dT%H:%M:%SZ", t)))
    if quote:
        fields.append(("quote", json.dumps(quote, ensure_ascii=False)))
    if replaces:
        fields.append(("replaces", replaces))
    data = ("---\n" + "".join("%s: %s\n" % kv for kv in fields) + "---\n\n" + text + "\n").encode("utf-8")
    stamp = time.strftime("%Y%m%dT%H%M%SZ", t)
    for n in range(1, 100):
        path = os.path.join(nd, "%s-%d.md" % (stamp, n))
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        return "%s/%s/%s-%d" % (lane, cp, stamp, n), path
    raise NoteError(409, "too many notes in one second; try again")


def write_round_note(state_dir, text, author="owner", via="file", target_ref="", now=None, quote=None, replaces=None):
    """A note on the round as a whole. It belongs to no sealed handoff, so there is no sha to match."""
    text = _checked_text(author, via, target_ref, text)
    if not os.path.isdir(state_dir):
        raise NoteError(404, "%s is not a round folder" % state_dir)
    ident, path = _new_file(state_dir, ROUND_LANE, ROUND_CP, [("target", "round"), ("target_ref", target_ref or ""),
                            ("author", author), ("via", via)], text, now, quote, replaces)
    return {"state": "written", "id": ident, "path": path, "target_sha256": None}


def write_note(state_dir, d, expect_sha, text, author="owner", via="web", target_ref="", now=None, quote=None,
               replaces=None):
    """Write one note on the sealed handoff `d` (lane/cp). Refused (nothing written) unless EXPECT_SHA is the start of the
    handoff's sealed body sha256. Returns {state: "written", id, path, target_sha256}."""
    lane, cp = split_dir(d)
    text = _checked_text(author, via, target_ref, text)
    if not SHA.match(expect_sha or ""):
        raise NoteError(400, "expect_sha is the 12+ hex digits of the handoff's sealed sha256 the page showed")
    cd = os.path.join(state_dir, lane, cp)
    if os.path.islink(os.path.join(state_dir, lane)) or not os.path.isfile(os.path.join(cd, "SEAL.json")):
        raise NoteError(404, "%s/%s is not a sealed checkpoint of this round" % (lane, cp))
    sha = _handoff().sealed_state(cd).get("handoff_sha256")
    if not sha or not sha.startswith(expect_sha):
        raise NoteError(409, "MISMATCH: %s/%s was sealed again since the page loaded (now %s, the page showed %s); "
                             "reload and read it again" % (lane, cp, (sha or "?")[:12], expect_sha[:12]))
    ident, path = _new_file(state_dir, lane, cp, [("lane", lane), ("checkpoint", cp), ("target", "handoff"),
                            ("target_ref", target_ref or ""), ("target_sha256", sha), ("author", author), ("via", via)],
                            text, now, quote, replaces)
    return {"state": "written", "id": ident, "path": path, "target_sha256": sha}


# -- processing notes (R7-INB-031) -------------------------------------------------------------
USED_RE = re.compile(r"[A-Za-z0-9._-]{1,80}\Z")


def open_notes(state_dir, lane=None):
    """Notes nobody has marked as used, oldest first; optionally one lane's."""
    return [n for n in notes(state_dir) if not n["used_in"] and (not lane or n["lane"] == lane)]


def open_note(state_dir, note_id):
    """The note `note_id`, still open: 400 for a malformed id, 404 for none, 409 once used or withdrawn."""
    parts = str(note_id or "").split("/")
    if len(parts) != 3 or not (parts[0] == ROUND_LANE or NAME.match(parts[0])) or not USED_RE.match(parts[2]):
        raise NoteError(400, "a note id is <lane>/<checkpoint>/<file name without .md>, as `pai agents notes list` prints it")
    d = None if parts[:2] == [ROUND_LANE, ROUND_CP] else "%s/%s" % (parts[0], parts[1])
    found = [n for n in notes(state_dir, d) if n["id"] == note_id]
    if not found:
        raise NoteError(404, "no note %s" % note_id)
    if found[0]["withdrawn"]:
        raise NoteError(409, "%s was withdrawn" % note_id)
    if found[0]["used_in"]:
        raise NoteError(409, "%s was already used in %s; a note is processed once" % (note_id, found[0]["used_in"]))
    return found[0]


def _append_used(state_dir, note_id, fields, now=None):
    lane, cp, stem = note_id.split("/")
    line = json.dumps(dict(fields, note=stem, checkpoint=cp, at=time.strftime("%Y-%m-%dT%H:%M:%SZ", now or time.gmtime())),
                      sort_keys=True, ensure_ascii=False) + "\n"
    fd = os.open(os.path.join(state_dir, "_notes", lane, "USED.jsonl"), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(line)
        f.flush()
        os.fsync(f.fileno())


def mark_used(state_dir, note_id, label, now=None):
    """Append `{note, checkpoint, in, at}` to the lane's USED.jsonl: this note was read by the step LABEL (a checkpoint or a
    Block, such as cp-C). Refused for an unknown note or one already used or withdrawn (a note is processed once; nothing is
    edited or removed)."""
    label = (label or "").strip()
    if not USED_RE.match(label) or label == WITHDRAWN:
        raise NoteError(400, "--in is the step that used the note: a checkpoint or Block name such as cp-C")
    open_note(state_dir, note_id)
    _append_used(state_dir, note_id, {"in": label}, now)
    return {"state": "used", "id": note_id, "in": label}


def withdraw(state_dir, note_id, by="owner", quote=None, reason="", replaced_by=None, now=None):
    """Take back an open note: one appended line, so it leaves the drafts and the open counts. The note file stays as it was
    written. A note a step already used cannot be withdrawn: the step has read it."""
    if by not in AUTHORS:
        raise NoteError(400, "by is owner or mastermind")
    reason = " ".join((reason or "").split())
    if len(reason) > MAX_TEXT or "\0" in reason:
        raise NoteError(400, "a reason is at most %d characters of text" % MAX_TEXT)
    open_note(state_dir, note_id)
    fields = {"in": WITHDRAWN, "withdrawn": True, "by": by}
    fields.update({k: v for k, v in (("quote", quote), ("reason", reason), ("replaced_by", replaced_by)) if v})
    _append_used(state_dir, note_id, fields, now)
    return {"state": WITHDRAWN, "id": note_id}


def _first_line(text, n=100):
    for l in text.splitlines():
        l = l.strip().lstrip("#-* ").strip()
        if l:
            return l[:n]
    return "(empty)"


def _next_number(df):
    """(prefix, next number, width) after the lane's last item id, or (prefix, None, 3)."""
    prefix = (df or {}).get("prefix") or "PREFIX"
    items = (df or {}).get("items")
    nums = [(int(m.group(1)), len(m.group(1))) for m in (re.search(r"-(\d+)$", i) for i in (items if isinstance(items, list) else
            re.findall(r"[A-Z0-9-]+-\d+", items or ""))) if m]
    if not nums:
        return prefix, None, 3
    return prefix, max(n for n, _ in nums) + 1, nums[0][1]


def drafts(r, lane):
    """{resume, items, notes}: plain-text drafts from the lane's open notes. `resume` is a message for the mastermind to read and
    send itself (never sent from here); `items` are lines for `pai queue add --from FILE` for the next Block."""
    mine = open_notes(r["state_dir"], lane)
    ln = next((x for x in r.get("lanes") or [] if x.get("name") == lane), {})
    prefix, num, width = _next_number(ln.get("def"))
    cps = sorted({n["checkpoint"] for n in mine})
    ask = ("The owner or the mastermind wrote them while reviewing; answer each one by its id in your next handoff (Decisions "
           "within authority: one line per note id), or say why not.")
    if lane == ROUND_LANE:
        head = ["Review notes on the whole round %s (%d open). %s" % (r.get("round") or "", len(mine), ask), ""]
    else:
        head = ["Review notes for lane %s (%d open, written on %s). %s" % (lane, len(mine), ", ".join(cps) or "-", ask), ""]
    body = []
    for n in mine:
        body += ["- note %s (%s on %s, %s%s)" % (n["id"], n["author"], n["checkpoint"], n["at"],
                                                  "; the handoff was sealed again since" if not n["current"] else "")]
        body += ["    " + l for l in n["text"].splitlines()]
        body += (["    (owner's words: %s)" % n["quote"]] if n.get("quote") else []) + [""]
    resume = "\n".join(head + body).rstrip() + "\n" if mine else ""
    items = []
    for i, n in enumerate(mine):
        ident = "%s-%0*d" % (prefix, width, num + i) if num else "%s-NNN" % prefix
        items.append("%s. %s (Source: note %s)" % (ident, _first_line(n["text"]), n["id"]))
    return {"resume": resume, "items": "\n".join(items) + ("\n" if items else ""), "notes": [n["id"] for n in mine]}


def write_drafts(r, lane, d=None):
    """Write the drafts to `<round folder>/_notes/<lane>/DRAFT-resume.txt` and `DRAFT-items.txt` (replaced each time: a draft is
    not a record). Returns the two paths; empty when there is no open note."""
    d = d or drafts(r, lane)
    if not d["notes"]:
        return []
    if not (lane == ROUND_LANE or NAME.match(lane)):
        raise NoteError(400, "lane is a lane name, or _round")
    folder = os.path.join(r["state_dir"], "_notes", lane)
    os.makedirs(folder, exist_ok=True)
    out = []
    for fn, text in (("DRAFT-resume.txt", d["resume"]), ("DRAFT-items.txt", d["items"])):
        p = os.path.join(folder, fn)
        tmp = "%s.%d.tmp" % (p, os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, p)
        out.append(p)
    return out


# -- the boss view ----------------------------------------------------------------------------
def _totals(text):
    m = TOTALS.search(text)
    if not m:
        return None
    line = m.group(0)
    open_ = sum(int(n) for k, n in TODO.findall(line))
    return {"done": int(m.group(1)), "total": int(m.group(2)), "open": open_}


ANSWER_COMMAND = "pai round answer %(lane)s --trust yes|no --write"  # the page never runs it; `pai round answer` takes --trust only
DIALOG_WORDS = {"trust": "the folder-trust question", "permission": "a permission question",
                "teach-auto-mode": "the \"Teach auto mode\" question", "other": "a question"}


def dialog_command(row):
    """What the owner runs for a lane held by a dialog: `pai round answer` answers the folder-trust dialog only; any other
    dialog is answered in the lane's own window (its tmux session, as `pai round status` names it), else read from `pai round status`."""
    if row.get("dialog") == "trust":
        return ANSWER_COMMAND % {"lane": row["lane"]}
    attach = (row.get("needs_owner") or {}).get("attach")
    return attach or "pai round status"


def dialog_todos(rows):
    """{lane: todo} for each lane whose row (pai round status) says it waits in a Claude Code dialog. The owner answers it;
    this only names the lane, what is asked and the command to run."""
    out = {}
    for row in rows or []:
        if row.get("state") == "blocked-on-dialog":
            kind = row.get("dialog") or "other"
            out[row["lane"]] = {"kind": "dialog", "id": "dialog:%s" % row["lane"], "dialog": kind,
                                "text": "lane %s is stopped at %s: read the screen (pai round status, or its tmux window) and answer it "
                                        "yourself" % (row["lane"], DIALOG_WORDS.get(kind, DIALOG_WORDS["other"])),
                                "command": dialog_command(row), "dir": None, "sha": None}
    return out


def boss(r, pending=None, rows=None):
    """{format, version, round, lanes: [{lane, goal, state, checkpoint, items, accept, todo, notes}], pending}.
    Everything is read from the round's folders each time; a lane that cannot be read says `unknown` and why."""
    h = _handoff()
    sd = r["state_dir"]
    pending = pending or []
    names = [ln.get("name") for ln in r.get("lanes") or [] if ln.get("name")]
    if not names and os.path.isdir(sd):
        names = [n for n in sorted(os.listdir(sd)) if NAME.match(n) and os.path.isdir(os.path.join(sd, n))
                 and _checkpoints(sd, n)]
    all_notes = notes(sd)
    dialogs = dialog_todos(rows)
    lanes = []
    for name in names:
        ln = next((x for x in r.get("lanes") or [] if x.get("name") == name), {})
        df = ln.get("def") or {}
        row = {"lane": name, "goal": df.get("goal") or "", "state": "no handoff yet", "checkpoint": None, "items": None,
               "accept": {"state": "not yet", "reason": "the lane has not sealed a handoff"}, "todo": [],
               "notes": sum(1 for n in all_notes if n["lane"] == name and not n["withdrawn"]),
               "notes_open": sum(1 for n in all_notes if n["lane"] == name and not n["used_in"])}
        try:
            cps = _checkpoints(sd, name)
            if cps:
                cp, cd = cps[-1]
                st = h.sealed_state(cd)
                row["checkpoint"] = cp
                row["items"] = _totals(_read(os.path.join(cd, "HANDOFF.md")))
                it = row["items"]
                finished = cp == "cp-final" or bool(it and it["open"] == 0 and it["total"])
                if st["problems"]:
                    row["accept"] = {"state": "not yet", "reason": "the sealed handoff has a problem: %s" % st["problems"][0]}
                elif st["status"] == "rejected":
                    row["accept"] = {"state": "not yet", "reason": "you rejected %s" % cp}
                elif st["approved"]:
                    row["accept"] = {"state": "already accepted", "reason": "%s was approved" % cp}
                else:
                    row["accept"] = {"state": "yes", "reason": "%s is sealed and its checks are on record%s" % (
                        cp, "" if finished else "; the lane has more to do after it")}
                row["state"] = "done" if finished else "working"
        except (OSError, ValueError, KeyError) as e:
            row.update(state="unknown", accept={"state": "unknown", "reason": "could not read %s: %s" % (name, e)})
        prefix = df.get("prefix") or ""
        for p in pending:
            mine = ((p["kind"] == "handoff" and str(p.get("dir") or "").split("/")[0] == name)
                    or (p["kind"] == "proposal" and p.get("lane") == name)
                    or (p["kind"] == "decision" and prefix and prefix in str((p.get("fields") or {}).get("blocks") or "")))
            if mine:
                what = {"handoff": "approve or reject the handoff %s" % (p.get("dir") or ""),
                        "proposal": "decide the AGENTS proposal %s" % p.get("id"),
                        "decision": "answer %s: %s" % (p.get("id"), p.get("title") or "")}[p["kind"]]
                row["todo"].append({"kind": p["kind"], "id": p.get("id"), "text": what, "dir": p.get("dir"),
                                    "sha": p.get("sha")})
        if name in dialogs:  # the lane cannot go on until the owner answers: first among what is theirs
            row["todo"].insert(0, dialogs[name])
        if row["todo"] and row["state"] != "unknown":
            row["state"] = "waiting for you"
        lanes.append(row)
    return {"format": "pai-round-boss", "version": 1, "round": r.get("round"), "lanes": lanes, "pending": len(pending),
            "round_notes_open": sum(1 for n in all_notes if n["lane"] == ROUND_LANE and not n["used_in"])}


# -- the decision ledger (R7-INB-030) ---------------------------------------------------------
ANSWER_BY = re.compile(r"by pai decide, (?P<at>[^,；）]+)(?:, by (?P<by>owner|mastermind))?(?:, via (?P<via>web|note))?"
                       r"(?:；owner said: “(?P<quote>[^”]*)”)?")
DEFAULT_WORDS = re.compile(r"默认|default", re.I)


def _json(path):
    try:
        import json
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def who_answered(answer):
    """{by, via, quote, at} from a decision sheet's answer text (`pai decide` record; F14). An answer written by hand
    (no `by pai decide`) is `by: unknown`: nothing is guessed."""
    m = ANSWER_BY.search(answer or "")
    if not m:
        return {"by": "unknown", "via": None, "quote": None, "at": None}
    return {"by": m.group("by") or "owner", "via": m.group("via") or "terminal", "quote": m.group("quote"), "at": m.group("at")}


def _by_string(by):
    """DECISION.json `by` of a handoff or proposal: "owner", "owner (web)", "mastermind"."""
    by = str(by or "owner")
    via = "web" if "(web)" in by else None
    return {"by": "mastermind" if by.startswith("mastermind") else ("owner" if by.startswith("owner") else by),
            "via": via, "quote": None}


def ledger(r, proposals=None):
    """{format: pai-decision-ledger/1, round, entries: [...]}. One entry per decision of the round, read from the files
    that already hold it (decision sheets, SEAL.json / DECISION.json of handoffs, proposals' seal and decision); nothing is
    stored for the ledger itself. Entry: {kind, id, title, state: open|decided, decision, evidence: {path, sha256},
    version: {sha256, what}, decided_by: {by, via, quote, at} | None, default: {text, applied}}.
    `applied` is true only when the sheet's answer says it took the default; an open decision shows what would happen."""
    import decide
    import round_board
    h = _handoff()
    sd = r["state_dir"]
    out = []
    for sheet in round_board.sheets(r):
        try:
            items = decide.parse(decide.read(sheet)[1]) if os.path.isfile(sheet) else []
        except decide.DecideError:
            continue
        rel = os.path.relpath(sheet, r.get("vault") or sd)
        for d in items:
            f = d["fields"]
            ans = f.get("answer")
            took = bool(ans and DEFAULT_WORDS.search(ans.split("（by pai decide")[0]))
            out.append({"kind": "decision", "id": d["id"], "title": d["title"], "state": "decided" if d["answered"] else "open",
                        "decision": (ans or "").split("（by pai decide")[0] or None,
                        "evidence": {"path": rel, "sha256": d["sha"]},
                        "version": {"sha256": d["sha"], "what": "the sheet item as it reads now (its sha256 changes when answered)"},
                        "decided_by": who_answered(ans) if d["answered"] else None,
                        "default": {"text": f.get("default") or "none written", "applied": took if d["answered"] else False}})
    for lane in sorted(os.listdir(sd)) if os.path.isdir(sd) else []:
        for cp, cd in _checkpoints(sd, lane):
            st = h.sealed_state(cd)
            dec = _json(os.path.join(cd, "DECISION.json"))
            decided = bool(dec and dec.get("decision"))
            sha = st.get("handoff_sha256")
            out.append({"kind": "handoff", "id": "%s/%s/%s" % (r["round"], lane, cp), "title": st.get("task") or cp,
                        "state": "decided" if decided else "open", "decision": (dec or {}).get("decision"),
                        "evidence": {"path": "%s/%s/HANDOFF.md" % (lane, cp), "sha256": sha},
                        "version": {"sha256": (dec or {}).get("body_sha256") or (dec or {}).get("handoff_sha256") or (sha if decided else None),
                                    "what": "sealed handoff body"},
                        "decided_by": dict(_by_string(dec.get("by")), at=dec.get("at")) if decided else None,
                        "stale": bool(decided and st.get("approval") == "stale"),
                        "default": {"text": "none: an undecided handoff stays unapproved (A-14)", "applied": False}})
    if proposals is None:
        import agents_inbox
        proposals = agents_inbox.inbox(sd)["proposals"]
    for e in proposals:
        dec = e.get("decision") or None
        decided = bool(dec and dec.get("decision"))
        out.append({"kind": "proposal", "id": e["id"], "title": e.get("title") or e["id"],
                    "state": "decided" if decided else "open", "decision": (dec or {}).get("decision"),
                    "evidence": {"path": "%s/proposals/%s" % (e.get("lane"), os.path.basename(e.get("file") or "")) if e.get("file") else e.get("file"),
                                 "sha256": e.get("sealed_sha256")},
                    "version": {"sha256": (dec or {}).get("sealed_sha256") if decided else None,
                                "what": "sealed proposal (note + patch)"
                                        + ("; the owner's edited patch " + str((dec or {}).get("patch_sha256"))[:16] if (dec or {}).get("decision") == "modified" else "")},
                    "stale": bool(decided and e.get("status") == "stale"),
                    "decided_by": dict(_by_string(dec.get("by")), via=dec.get("via") or None, at=dec.get("at")) if decided else None,
                    "default": {"text": "none: an undecided proposal stays in the inbox (A-14)", "applied": False}})
    out.sort(key=lambda x: (x["state"] != "open", x["kind"], x["id"]))
    return {"format": "pai-decision-ledger", "version": 1, "round": r.get("round"), "entries": out,
            "counts": {"open": sum(1 for x in out if x["state"] == "open"), "decided": sum(1 for x in out if x["state"] == "decided")}}


# -- the command: pai agents notes ... -------------------------------------------------------
def load(round_arg):
    """The round record of a round folder or ROUND.json; a folder kept by hand gets a record without lanes."""
    import round as rnd
    path = os.path.abspath(os.path.expanduser(round_arg))
    folder = os.path.dirname(path) if path.endswith(".json") else path
    try:
        return rnd.load_round(os.path.join(folder, "ROUND.json"))
    except rnd.RoundError:
        if not os.path.isdir(folder):
            raise NoteError(404, "%s is not a round folder" % folder)
        return {"round": os.path.basename(folder), "state_dir": folder, "lanes": []}


def _add(r, a):
    """`pai agents notes add`: the same note the page writes. Who may sign it follows `pai decide answer --by`."""
    import decide
    try:
        by, quote = decide.check_by(a.by, a.quote)
    except decide.DecideError as e:
        raise NoteError(400, str(e))
    body = a.text
    if a.file:
        try:
            with open(a.file, encoding="utf-8") as f:
                body = f.read(4 * MAX_TEXT + 1)
        except (OSError, UnicodeDecodeError) as e:
            raise NoteError(400, "cannot read %s: %s" % (a.file, e))
    if a.replaces:
        old = open_note(r["state_dir"], a.replaces)
        if old["lane"] != (ROUND_LANE if a.dir == ROUND_LANE else a.dir.split("/")[0]):
            raise NoteError(400, "--replaces: %s is a note of %s, not of the lane this one is written on" % (a.replaces, old["lane"]))
    if a.dir == ROUND_LANE:
        if a.expect_sha:
            raise NoteError(400, "a note on the whole round has no sealed handoff: leave --expect-sha out")
        _checked_text(by, "file", a.target_ref, body)
        if not a.write:
            print("preview: a note by %s on the whole round (nothing is written; add --write)" % by)
            return 0
        res = write_round_note(r["state_dir"], body, author=by, target_ref=a.target_ref, quote=quote or None,
                               replaces=a.replaces)
        return _written(r, a, res, by, quote)
    if not a.expect_sha:
        lane, cp = split_dir(a.dir)
        cd = os.path.join(r["state_dir"], lane, cp)
        sha = _handoff().sealed_state(cd).get("handoff_sha256") if os.path.isfile(os.path.join(cd, "SEAL.json")) else None
        if not sha:
            raise NoteError(404, "%s/%s is not a sealed checkpoint of this round" % (lane, cp))
        if a.write:
            raise NoteError(400, "--write needs --expect-sha: read %s/HANDOFF.md, then add --expect-sha %s" % (cd, sha[:16]))
        print("preview: a note by %s on %s (nothing is written)\nread %s/HANDOFF.md, then run it again with  "
              "--expect-sha %s --write" % (by, a.dir, cd, sha[:16]))
        return 0
    if not a.write:
        print("preview: a note by %s on %s against sha %s (nothing is written; add --write)" % (by, a.dir, a.expect_sha[:16]))
        return 0
    res = write_note(r["state_dir"], a.dir, a.expect_sha, body, author=by, via="file", target_ref=a.target_ref,
                     quote=quote or None, replaces=a.replaces)
    return _written(r, a, res, by, quote)


def _written(r, a, res, by, quote):
    print("%s: written to %s" % (res["id"], res["path"]))
    if a.replaces:
        withdraw(r["state_dir"], a.replaces, by=by, quote=quote or None, replaced_by=res["id"])
        print("%s: withdrawn, replaced by %s" % (a.replaces, res["id"]))
    return 0


def _withdraw(r, a):
    """`pai agents notes withdraw`: who may take a note back follows the same rule as who may write one."""
    import decide
    try:
        by, quote = decide.check_by(a.by, a.quote)
    except decide.DecideError as e:
        raise NoteError(400, str(e))
    note = open_note(r["state_dir"], a.note)
    if not a.write:
        print("preview: %s would withdraw %s (%s: %s); nothing is written; add --write" % (
            by, a.note, note["author"], _first_line(note["text"])))
        return 0
    withdraw(r["state_dir"], a.note, by=by, quote=quote or None, reason=a.reason)
    print("%s: withdrawn (the note file stays; it is in no draft and not counted as open)" % a.note)
    return 0


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(prog="pai agents notes", description="review notes on sealed handoffs and on a round: write one, "
                                 "list the open ones, draft the next step's input from them, mark one as used, withdraw one")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list", help="the notes of a round (open ones unless --all)")
    ls.add_argument("round")
    ls.add_argument("--lane")
    ls.add_argument("--all", action="store_true", help="also the notes already used or withdrawn")
    ls.add_argument("--json", action="store_true")
    dr = sub.add_parser("draft", help="a resume message for the mastermind and next-Block item lines from the lane's open notes "
                        "(plain text; nothing is sent)")
    dr.add_argument("round")
    dr.add_argument("lane", help="a lane, or _round for the notes on the whole round")
    dr.add_argument("--write", action="store_true", help="write DRAFT-resume.txt and DRAFT-items.txt under _notes/<lane>/")
    ad = sub.add_parser("add", help="write one note on a sealed handoff or on the whole round (preview unless --write)")
    ad.add_argument("round")
    ad.add_argument("dir", help="the handoff: <lane>/<checkpoint>; or _round for a note on the whole round")
    text = ad.add_mutually_exclusive_group(required=True)
    text.add_argument("--text", help="the note")
    text.add_argument("--file", help="read the note from this UTF-8 file")
    ad.add_argument("--expect-sha", help="12+ hex digits of the sealed handoff you read (the preview prints it)")
    ad.add_argument("--target-ref", default="", help="the item or proposal the note is about")
    ad.add_argument("--by", choices=AUTHORS, help="who says it (default owner; in an agent session it must be mastermind)")
    ad.add_argument("--quote", help="with --by mastermind: the owner's words")
    ad.add_argument("--replaces", metavar="NOTE_ID", help="an open note of the same lane that this one corrects: it is "
                    "withdrawn (its file stays)")
    ad.add_argument("--write", action="store_true")
    wd = sub.add_parser("withdraw", help="take back one open note (append-only; preview unless --write)")
    wd.add_argument("round")
    wd.add_argument("note", help="the id `list` prints: <lane>/<checkpoint>/<file>")
    wd.add_argument("--reason", default="", help="why, kept beside the mark")
    wd.add_argument("--by", choices=AUTHORS, help="who takes it back (default owner; in an agent session it must be mastermind)")
    wd.add_argument("--quote", help="with --by mastermind: the owner's words")
    wd.add_argument("--write", action="store_true")
    dn = sub.add_parser("done", help="mark one note as used by a step (append-only)")
    dn.add_argument("round")
    dn.add_argument("note", help="the id `list` prints: <lane>/<checkpoint>/<file>")
    dn.add_argument("--in", dest="label", required=True, help="the checkpoint or Block that used it, such as cp-C")
    a = ap.parse_args(argv)
    try:
        r = load(a.round)
        if a.cmd == "list":
            got = notes(r["state_dir"]) if a.all else open_notes(r["state_dir"])
            got = [n for n in got if not a.lane or n["lane"] == a.lane]
            if a.json:
                print(json.dumps(got, indent=1, ensure_ascii=False))
                return 0
            for n in got:
                print("%s  %s  %s  %s%s" % (n["id"], n["author"], n["at"], "withdrawn  " if n["withdrawn"] else
                                            "used in %s  " % n["used_in"] if n["used_in"] else "",
                                            _first_line(n["text"])))
            print("%d note(s)%s" % (len(got), "" if a.all else " open"))
            return 0
        if a.cmd == "add":
            return _add(r, a)
        if a.cmd == "withdraw":
            return _withdraw(r, a)
        if a.cmd == "draft":
            whole = len(open_notes(r["state_dir"], ROUND_LANE)) if a.lane != ROUND_LANE else 0
            if whole:
                print("%d open note(s) on the whole round are not in this draft: pai agents notes draft %s %s\n" % (
                    whole, shlex.quote(a.round), ROUND_LANE))
            d = drafts(r, a.lane)
            if not d["notes"]:
                print("no open note for lane %s" % a.lane)
                return 0
            print(d["resume"] + "\nNext Block item drafts (pai queue add FILE --from <this text>):\n" + d["items"])
            if a.write:
                for p in write_drafts(r, a.lane, d):
                    print("wrote %s" % p)
            else:
                print("(preview: add --write to save the two drafts; nothing is sent either way)")
            return 0
        res = mark_used(r["state_dir"], a.note, a.label)
        print("%s: used in %s" % (res["id"], res["in"]))
        return 0
    except NoteError as e:
        print("pai agents notes: %s" % e)
        return 2
