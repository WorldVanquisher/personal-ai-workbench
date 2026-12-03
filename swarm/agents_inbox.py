"""pai agents seal / approve / reject / modify / inbox / prplan / log / revert: L3 rule proposals.

Interface: Agent Inbox/R7-prep/design/B4-PROPOSAL-INBOX.md (pai-agents-proposal/1). The approval
rules are those of HANDOFF v2 (pai/handoff.py, docs/HANDOFF-V2.md): what is approved is a sha256
the owner saw, a decision is written once (O_EXCL), and bytes that changed after sealing are
marked stale and never approved.

    pai agents seal FILE.md [--repo PATH] [--head REV] [--jev]
    pai agents approve FILE.md --expect-sha SHA12+ [--by NAME]
    pai agents approve --from-vault FILE.md [--by NAME]
    pai agents reject FILE.md --expect-sha SHA12+ --reason TEXT
    pai agents modify FILE.md --expect-sha SHA12+ --patch EDITED.patch [--by NAME]
    pai agents inbox ROUND_DIR [--json] [--write-vault] [--decisions [--write]]
    pai agents plan ...              (the split plan; swarm/agents_plan.py)

Where things are (B4 §1):

    <vault>/Agent Inbox/<ROUND>/<lane>/proposals/AGENTS-<topic>.md      the worker's note
    <vault>/Agent Inbox/<ROUND>/<lane>/proposals/AGENTS-<topic>.patch   the worker's diff (L0/L1 only)
    .../AGENTS-<topic>.SEAL.json       pai: sha256s, applies, affected lanes, conflicts, JEV
    .../AGENTS-<topic>.DECISION.json   pai: the owner's one decision (approved/rejected/modified)
    .../AGENTS-<topic>.owner.patch     pai: the owner's edited patch (modified)
    <vault>/Agent Inbox/<ROUND>/AGENTS-INBOX.md                         a generated view, not state

The state of a proposal lives only in its own files; the inbox view, the decision sheet entries
and the PR plan can always be generated again from them. Standard library only.
"""
import argparse
import datetime
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

FORMAT = "pai-agents-proposal/1"
SEAL_FORMAT = "pai-agents-proposal-seal"
DECISION_FORMAT = "pai-agents-proposal-decision"
INBOX_FORMAT = "pai-agents-inbox"
PRPLAN_FORMAT = "pai-agents-pr-plan"
LOG_NAME = "RULES-LOG.jsonl"
INBOX_NOTE = "AGENTS-INBOX.md"
PR_PLAN_NAME = "AGENTS-PR-PLAN.json"
ID_RE = re.compile(r"[A-Za-z][A-Za-z0-9._-]{0,39}\Z")
SHA_RE = re.compile(r"[0-9a-f]{12,64}\Z")
MAX_MD = 65536
MAX_PATCH = 1024 * 1024
DIFF_SHOWN = 20000
L0_FILES = ("AGENTS.md", "CLAUDE.md", ".claude/CLAUDE.md")
L1_DIR = "docs/contracts/"
ACTIONS = {"approve": "approved", "approved": "approved", "reject": "rejected", "rejected": "rejected",
           "modify": "modified", "modified": "modified"}


class ProposalError(Exception):
    """A refusal; nothing was recorded."""


def _handoff():
    """pai/handoff.py (sha of a body, front matter, write-once files), as wtpr imports it."""
    try:
        from pai import handoff
    except ImportError:  # the workbench started without the pai package on sys.path (its own tests)
        sys.path.insert(0, os.path.dirname(HERE))
        from pai import handoff
    return handoff


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _now(now=None):
    return (now or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read(path, limit, what):
    try:
        with open(path, "rb") as f:
            data = f.read(limit + 1)
    except OSError as e:
        raise ProposalError("cannot read %s %s (%s)" % (what, path, e.strerror or e))
    if len(data) > limit:
        raise ProposalError("%s %s is larger than %d bytes" % (what, path, limit))
    return data


def _write_json_new(path, doc):
    """Write once (O_EXCL); FileExistsError when someone else wrote it first."""
    _handoff()._write_new(path, (json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8"))


def _one_line(value, what):
    value = (value or "").strip()
    if "\n" in value or "\r" in value:
        raise ProposalError("%s must be a single line" % what)
    if len(value) > 500:
        raise ProposalError("%s is longer than 500 characters" % what)
    return value


def _load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise ProposalError("%s is not readable JSON (%s)" % (path, e))
    return doc if isinstance(doc, dict) else None


# ---------------------------------------------------------------- reading one proposal

def side_paths(md_path):
    """{seal, decision, owner_patch} next to AGENTS-<topic>.md."""
    stem = md_path[:-3] if md_path.endswith(".md") else md_path
    return {"seal": stem + ".SEAL.json", "decision": stem + ".DECISION.json", "owner_patch": stem + ".owner.patch"}


def round_dir_of(md_path):
    """<round_dir>/<lane>/proposals/AGENTS-x.md -> <round_dir>."""
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(md_path))))


def read_proposal(md_path):
    """{path, topic, meta, text, body_sha256, patch_path, patch, patch_sha256, seal, decision, lane, round}.
    ProposalError when the note is not a pai-agents-proposal/1."""
    md_path = os.path.abspath(md_path)
    name = os.path.basename(md_path)
    if not (name.startswith("AGENTS-") and name.endswith(".md")) or name.endswith((".SEAL.md", ".owner.md")):
        raise ProposalError("%s: a proposal note is named AGENTS-<topic>.md" % md_path)
    if os.path.islink(md_path):
        raise ProposalError("%s is a link; pai does not read proposals through links" % md_path)
    raw = _read(md_path, MAX_MD, "proposal")
    try:
        text = raw.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise ProposalError("%s is not UTF-8" % md_path)
    h = _handoff()
    try:
        meta = h._front_matter(text)
    except ValueError as e:
        raise ProposalError("%s: %s (front matter of pai-agents-proposal/1, B4 §2)" % (md_path, e))
    if meta.get("format") != FORMAT:
        raise ProposalError("%s: format is %r, not %s" % (md_path, meta.get("format"), FORMAT))
    if not ID_RE.match(meta.get("id", "")):
        raise ProposalError("%s: id %r is not a proposal id like R7-RUL-P001" % (md_path, meta.get("id")))
    topic = name[len("AGENTS-"):-3]
    pname = meta.get("patch") or "AGENTS-%s.patch" % topic
    if os.path.basename(pname) != pname or not (pname.startswith("AGENTS-") and pname.endswith(".patch")):
        raise ProposalError("%s: patch %r must be a file AGENTS-<topic>.patch next to the note" % (md_path, pname))
    ppath = os.path.join(os.path.dirname(md_path), pname)
    if os.path.islink(ppath):
        raise ProposalError("%s is a link; pai does not read patches through links" % ppath)
    patch = _read(ppath, MAX_PATCH, "patch") if os.path.exists(ppath) else None
    sides = side_paths(md_path)
    lane_dir = os.path.dirname(os.path.dirname(md_path))
    return {"path": md_path, "topic": topic, "meta": meta, "text": text, "body_sha256": h.body_sha(text),
            "patch_path": ppath, "patch": patch, "patch_sha256": _sha(patch) if patch is not None else None,
            "seal": _load_json(sides["seal"]), "decision": _load_json(sides["decision"]),
            "lane": meta.get("lane") or os.path.basename(lane_dir),
            "round": meta.get("round") or os.path.basename(os.path.dirname(lane_dir))}


def sealed_of(body_sha, patch_sha):
    """What the owner approves: sha256(body_sha256 + "\\n" + patch_sha256) (B4 §3)."""
    return _sha(("%s\n%s" % (body_sha, patch_sha)).encode("ascii"))


def _set_front(md_path, updates):
    """Write status/approved/approval/... into the note's front matter; the body is untouched."""
    h = _handoff()
    with open(md_path, "rb") as f:
        text = f.read().decode("utf-8").replace("\r\n", "\n")
    new = h.with_front_matter(text, updates)
    if h.body_sha(new) != h.body_sha(text):  # never: with_front_matter keeps the body
        raise ProposalError("internal: the front matter update would change the body")
    h._replace(md_path, new.encode("utf-8"))


# ---------------------------------------------------------------- the patch

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _path_of(spec):
    spec = spec.split("\t")[0].strip()
    if spec == "/dev/null":
        return None
    if spec.startswith('"'):
        raise ProposalError("quoted file names in the patch are not supported: %s" % spec)
    return spec[2:] if spec[:2] in ("a/", "b/") else spec


def parse_patch(data):
    """[{old, new, path, hunks: [{old_start, old_len, new_start, new_len}], removed: [old line numbers],
    added: [text]}] of a unified diff. ProposalError for a binary patch or one with no file."""
    try:
        text = data.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise ProposalError("the patch is not UTF-8 text")
    if "GIT binary patch" in text or "\nBinary files " in "\n" + text:
        raise ProposalError("the patch is binary; a rule proposal changes text files only")
    files, cur, i = [], None, 0
    lines = text.split("\n")
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
            old, new = _path_of(ln[4:]), _path_of(lines[i + 1][4:])
            cur = {"old": old, "new": new, "path": new or old, "hunks": [], "removed": [], "removed_text": [], "added": []}
            files.append(cur)
            i += 2
            continue
        m = HUNK_RE.match(ln)
        if m and cur is not None:
            os_, ol, ns, nl = int(m.group(1)), int(m.group(2) or 1), int(m.group(3)), int(m.group(4) or 1)
            cur["hunks"].append({"old_start": os_, "old_len": ol, "new_start": ns, "new_len": nl})
            o, n, i = os_, ns, i + 1
            while i < len(lines) and (o < os_ + ol or n < ns + nl):
                body = lines[i]
                if body.startswith("\\"):
                    i += 1
                    continue
                tag = body[:1]
                if tag == "-":
                    cur["removed"].append(o)
                    cur["removed_text"].append(body[1:])
                    o += 1
                elif tag == "+":
                    cur["added"].append(body[1:])
                    n += 1
                else:
                    o += 1
                    n += 1
                i += 1
            continue
        i += 1
    if not files or not any(f["hunks"] for f in files):
        raise ProposalError("the patch changes no file (expected a unified diff: --- a/FILE, +++ b/FILE, @@ hunks)")
    for f in files:
        p = f["path"] or ""
        if p.startswith("/") or ".." in p.split("/") or "\\" in p:
            raise ProposalError("the patch names %r: only repository-relative paths" % p)
    return files


def layer_of(path, split=None):
    """L0, L1 or None (not a rule file) for a repository-relative path. Split plan dests with layer
    constitution / contract count too (B4 §3)."""
    if path in L0_FILES:
        return "L0"
    if path.startswith(L1_DIR) and path.endswith(".md"):
        return "L1"
    for d in (split or {}).get("dests") or []:
        if isinstance(d, dict) and d.get("file") == path:
            return {"constitution": "L0", "contract": "L1"}.get(d.get("layer"))
    return None


# ---------------------------------------------------------------- applies (git apply --check on a temporary copy)

def _git(repo, *args, input=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k.startswith(("GIT_AUTHOR_", "GIT_COMMITTER_"))}
    return subprocess.run(["git", "-C", repo] + list(args), input=input, capture_output=True, env=env, timeout=60)


def rev_sha(repo, rev):
    r = _git(repo, "rev-parse", "--verify", "--quiet", "%s^{commit}" % rev)
    return r.stdout.decode().strip() if r.returncode == 0 else None


def file_at(repo, rev, path):
    """Bytes of PATH at REV, or None when it is not there."""
    r = _git(repo, "show", "%s:%s" % (rev, path))
    return r.stdout if r.returncode == 0 else None


def apply_check(repo, rev, patch, files):
    """(ok, detail): does PATCH apply to the files of REV? Run in a temporary folder holding only those
    files, so the repository, its index and its worktrees are never touched."""
    tmp = tempfile.mkdtemp(prefix="pai-agents-apply-")
    try:
        for f in files:
            if f["old"]:
                data = file_at(repo, rev, f["old"])
                if data is None:
                    return False, "%s does not exist at %s" % (f["old"], rev[:12])
                p = os.path.join(tmp, f["old"])
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "wb") as fh:
                    fh.write(data)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["GIT_CEILING_DIRECTORIES"] = os.path.dirname(tmp)
        r = subprocess.run(["git", "apply", "--check", "-"], cwd=tmp, input=patch, capture_output=True, env=env,
                           timeout=60)
        return r.returncode == 0, (r.stderr.decode("utf-8", "replace").strip()[:500] or "ok")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def apply_result(repo, rev, patch, files):
    """{path: text} of the changed files as they read after PATCH applied to REV (temporary folder, like apply_check);
    None when it does not apply or there is no repository."""
    if not (repo and rev):
        return None
    tmp = tempfile.mkdtemp(prefix="pai-agents-after-")
    try:
        for f in files:
            if f["old"]:
                data = file_at(repo, rev, f["old"])
                if data is None:
                    return None
                p = os.path.join(tmp, f["old"])
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "wb") as fh:
                    fh.write(data)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["GIT_CEILING_DIRECTORIES"] = os.path.dirname(tmp)
        if subprocess.run(["git", "apply", "-"], cwd=tmp, input=patch, capture_output=True, env=env, timeout=60).returncode:
            return None
        out = {}
        for f in files:
            if f["new"]:
                try:
                    with open(os.path.join(tmp, f["new"]), encoding="utf-8", errors="replace") as fh:
                        out[f["new"]] = fh.read()
                except OSError:
                    out[f["new"]] = ""
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def applies(repo, base, head, patch, files):
    """{at_base, at_head, base_sha, head_sha, detail}; None values when there is no repository."""
    out = {"at_base": None, "at_head": None, "base_sha": None, "head_sha": None, "detail": {}}
    if not repo:
        out["detail"]["why"] = "no repository given: not checked"
        return out
    for key, rev in (("base", base), ("head", head or "HEAD")):
        sha = rev_sha(repo, rev) if rev else None
        out[key + "_sha"] = sha
        if not sha:
            out["detail"][key] = "%s is not a commit of %s" % (rev, repo) if rev else "no base_sha in the note"
            continue
        ok, why = apply_check(repo, sha, patch, files)
        out["at_" + key] = ok
        out["detail"][key] = why
    return out


def lane_head(repo, round_rec, lane, hint=None):
    """The commit a lane's proposal is checked against besides the base: the lane's own branch (ROUND.json), else
    HINT (the head_sha of the handoff being sealed, or the caller's). None only when neither is known: applies() then
    reads the repository's HEAD, which is right for a proposal that belongs to no lane. The main clone's HEAD is never
    a lane's head (it may hold the owner's own local commits)."""
    if not repo:
        return hint
    branch = next((l.get("branch") for l in (round_rec or {}).get("lanes") or [] if l.get("name") == lane), None)
    for rev in (branch, hint):
        if rev and rev_sha(repo, rev):
            return rev
    return branch or hint


# ---------------------------------------------------------------- affected lanes (R7-INB-003)

def _norm(p):
    p = (p or "").strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def paths_overlap(a, b):
    """True when two repository paths, folders (trailing /) or globs can name the same file."""
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return False
    if a == b or fnmatch.fnmatchcase(a, b) or fnmatch.fnmatchcase(b, a):
        return True
    sa, sb = re.split(r"[*?\[]", a, 1)[0], re.split(r"[*?\[]", b, 1)[0]  # the literal folder part of a glob
    da = sa if sa.endswith("/") or sa != a else (a.rstrip("/") + "/" if a.endswith("/") else None)
    db = sb if sb.endswith("/") or sb != b else (b.rstrip("/") + "/" if b.endswith("/") else None)
    if da and (b.startswith(da) or (db and (da.startswith(db) or db.startswith(da)))):
        return True
    if db and a.startswith(db):
        return True
    return False


def is_path_glob(x):
    """A split plan's dests[].paths entry that is a repository glob (AGT N6, C4 N6): routes (`/speaking/*`), env
    vars and other text written there by older plans are skipped, never matched (dests[].triggers is for people)."""
    return isinstance(x, str) and bool(x.strip()) and not x.startswith("/") and not any(c in x for c in " `\t")


def lane_scope(lane_rec):
    """The paths a lane writes, from ROUND.json's def (B2 §3): def.scope.write + def.scope.append_only.
    Accepts both the nested TOML shape ({"scope": {"write": [...]}}) and dotted keys."""
    d = (lane_rec or {}).get("def") or {}
    sc = d.get("scope") if isinstance(d.get("scope"), dict) else {}
    out = []
    for key in ("write", "append_only"):
        v = sc.get(key, d.get("scope." + key)) or []
        out += [str(x) for x in v] if isinstance(v, list) else []
    return out


def affects_lanes(files, round_rec=None, split=None, l0_lines=None):
    """[{lane, why}] for the lanes whose rules change with this patch (B4 §3):
    - an L0 file: every lane (Claude imports AGENTS.md, Codex embeds it: B2 §6);
    - an L1 contract: lanes listing it in def.contracts, and lanes whose def.scope overlaps the
      contract's dests[].paths (globs only; dests[].triggers is ignored) in the split plan; a lane
      without def (a 0.5.0 ROUND.json) is listed with why "unknown: ...";
    - L0 lines the split plan maps to a contract count as that contract too (a repository that has
      not been split yet)."""
    lanes = (round_rec or {}).get("lanes") or []
    dests = {d.get("file"): d for d in (split or {}).get("dests") or [] if isinstance(d, dict)}
    out, seen = [], set()

    def add(name, why):
        if name not in seen:
            seen.add(name)
            out.append({"lane": name, "why": why})

    for f in files:
        path, layer = f["path"], layer_of(f["path"], split)
        contracts = []
        if layer == "L0":
            for ln in lanes:
                add(ln["name"], "%s is L0: every lane loads it" % path)
            for seg in (split or {}).get("segments") or []:
                lines = seg.get("lines") or [0, -1]
                dest = (seg.get("dest") or {}).get("file")
                if dest in dests and any(lines[0] <= n <= lines[1] for n in f["removed"]):
                    contracts.append(dest)
        else:
            contracts.append(path)
        for c in contracts:
            cpaths = [x for x in (dests.get(c) or {}).get("paths") or [] if is_path_glob(x)]
            for ln in lanes:
                d = ln.get("def")
                if not isinstance(d, dict):
                    add(ln["name"], "unknown: ROUND.json has no def for this lane (a 0.5.0 round), scope not known")
                    continue
                if c in (d.get("contracts") or []):
                    add(ln["name"], "lists contract %s" % c)
                    continue
                hit = next(((s, p) for s in lane_scope(ln) for p in cpaths if paths_overlap(s, p)), None)
                if hit:
                    add(ln["name"], "scope %s overlaps contract %s paths %s" % (hit[0], c, hit[1]))
    return out


def load_round_rec(round_dir):
    """ROUND.json of the round folder (pai-round/1), or None."""
    p = os.path.join(round_dir, "ROUND.json")
    try:
        doc = _load_json(p)
    except ProposalError:
        return None
    return doc if doc and doc.get("format") == "pai-round" and isinstance(doc.get("lanes"), list) else None


def load_split(repo):
    """The repository's AGENTS-SPLIT.json (pai-agents-split/1), or None."""
    if not repo:
        return None
    try:
        doc = _load_json(os.path.join(repo, "AGENTS-SPLIT.json"))
    except ProposalError:
        return None
    return doc if doc and doc.get("format") == "pai-agents-split" else None


# ---------------------------------------------------------------- conflicts with existing rules

def conflicts_with(repo, rev, files):
    """Rules (rules_view.extract_rules, RUL) whose source lines this patch removes or rewrites:
    [{rule, file, line, kind: rule-rule, note}]. Empty while extract_rules is the day-0 stub."""
    if not repo or not rev:
        return []
    try:
        import rules_view
    except ImportError:
        return []
    out = []
    for f in files:
        if not f["old"] or not f["removed"]:
            continue
        data = file_at(repo, rev, f["old"])
        if data is None:
            continue
        layer = layer_of(f["old"]) or "L1"
        try:
            rules = rules_view.extract_rules(f["old"], data.decode("utf-8", "replace"), layer, [])
        except Exception:  # noqa: BLE001  RUL's function; a failure there must not stop sealing
            rules = []
        removed = set(f["removed"])
        for r in rules or []:
            src = r.get("source") or {}
            a, b = src.get("line") or 0, src.get("end_line") or src.get("line") or 0
            if any(a <= n <= b for n in removed):
                out.append({"rule": r.get("id"), "file": f["old"], "line": a, "kind": "rule-rule",
                            "note": "changed or removed by this proposal", "text": (r.get("text") or "")[:200]})
    return out


# ---------------------------------------------------------------- JEV (R7-INB-004): ranking only

JEV_KIND = "agents-proposal"
CJK_RE = re.compile(r"[㐀-鿿豈-﫿]")
# Wording: docs/research/JEV-QUESTIONS.md §4. CLEAR is the calibrated Q2 of §1.1 applied to a change.
JEV_QUESTIONS = {
    "clear": "A careful developer given THE CHANGE above would know what action the changed rule "
             "requires or forbids. Answer yes unless the change is vague, contradictory, or uses undefined terms.",
    "conflict": "Two of the RULES AFTER THE CHANGE above contradict each other: one of them requires something another "
                "one forbids, so no one could follow both. Answer yes only for a direct contradiction between two rules "
                "that are both written in the text above.",
}


def lang_of(text):
    """zh when at least a fifth of the letters are CJK, else en (scores are compared within one language)."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return "en"
    return "zh" if sum(1 for c in letters if CJK_RE.match(c)) * 5 >= len(letters) else "en"


def jev_state_text(existing, files, after=None):
    """What JEV reads (R7-INB-029): the rules as they read AFTER the change, whole, then the change itself (deleted lines
    marked "- ", added "+ "). The conflict question asks about the rules after the change contradicting each other, not
    about the change against the old rules: calibration at Block B showed a replacement read as a contradiction of the
    line it replaces. AFTER is {file: text}; without it (no repository) the old text plus the added lines stands in."""
    removed = "\n".join("- " + r for f in files for r in f.get("removed_text") or [])
    added = "\n".join("+ " + a for f in files for a in f["added"])
    if after:
        rules = "\n\n".join(after[k] for k in sorted(after))
    else:
        gone = {r for f in files for r in f.get("removed_text") or []}
        rules = "\n".join([l for l in (existing or "").split("\n") if l not in gone] + [a for f in files for a in f["added"]])
    return ("RULES AFTER THE CHANGE (the whole text of the changed rule files once the change is applied):\n%s\n\n"
            "THE CHANGE. Lines marked \"- \" were DELETED; lines marked \"+ \" were ADDED.\n%s\n%s"
            % (rules[:12000] or "(none)", removed[:4000] or "(no line is deleted)", added[:6000] or "(no line is added)"))


def jev_scores(existing, files, ask=None, after=None):
    """{ambiguity, conflict, lang, state, detail, questions}. A hint for ordering the inbox; never a gate
    (C3 A-15). ASK defaults to swarm/jev.py's ask (its usage goes to the JEV usage ledger)."""
    lang = lang_of("\n".join(a for f in files for a in f["added"]))
    out = {"ambiguity": None, "conflict": None, "lang": lang, "state": "off", "detail": "",
           "questions": "docs/research/JEV-QUESTIONS.md#4-agents-proposals-r7-inb-004"}
    if ask is None:
        import jev
        if not jev.available():
            out.update(state="skipped", detail="no JEV key (TYPESAFE_API_KEY or the credential store)")
            return out
        ask = lambda s, q: jev.ask(s, q, kind=JEV_KIND)  # noqa: E731
    qs = {k: {"type": "noul", "instructions": v} for k, v in JEV_QUESTIONS.items()}
    try:
        ans = ask(jev_state_text(existing, files, after), qs)
    except Exception as e:  # noqa: BLE001  timeout, HTTP error, no network: the seal goes on without scores
        out.update(state="error", detail=("%s: %s" % (type(e).__name__, e))[:200])
        return out
    vals = {}
    for k in qs:
        a = ans.get(k) if isinstance(ans, dict) else None
        v = a.get("noul") if isinstance(a, dict) else None
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not 0 <= v <= 1:
            out.update(state="malformed", detail="no probability for %s" % k)
            return out
        vals[k] = float(v)
    out.update(ambiguity=round(1 - vals["clear"], 3), conflict=round(vals["conflict"], 3), state="ok",
               detail="scored by JEV (a hint for ordering, never a gate)")
    return out


# ---------------------------------------------------------------- seal (R7-INB-002)

def lint(meta, files, layers, text):
    out = []
    declared = [t.strip() for t in (meta.get("targets") or "").split(",") if t.strip()]
    actual = sorted({f["path"] for f in files})
    if declared and sorted(declared) != actual:
        out.append({"level": "WARN", "message": "targets says %s; the patch changes %s" % (", ".join(declared),
                                                                                           ", ".join(actual))})
    want = "+".join(sorted(set(layers)))
    if meta.get("layer") and meta["layer"] != want:
        out.append({"level": "WARN", "message": "layer says %s; the patch changes %s files" % (meta["layer"], want)})
    if any(re.search(r"\bR\d+-\d{8}\b|\bR\d+-[A-Z]{3}-\d{3}\b", a) for f in files for a in f["added"]):
        out.append({"level": "WARN", "message": "adds a round or item id to a rule file (rules outlive rounds)"})
    if any(f["new"] is None for f in files):
        out.append({"level": "WARN", "message": "deletes a rule file"})
    h = _handoff()
    for sec in ("Why", "Change"):
        if sec not in dict(h.sections(text)):
            out.append({"level": "WARN", "message": "the note has no ## %s section (B4 §2)" % sec})
    return out


def seal_proposal(md_path, repo=None, use_jev=False, now=None, *, head=None, round_rec=None, split=None,
                  jev_ask=None, checkpoint=None):
    """Check a proposal and freeze it: AGENTS-<topic>.SEAL.json (B4 §3). Returns the seal record with
    `state` sealed | unchanged. Refused (ProposalError, nothing written): not a pai-agents-proposal/1, no
    patch, a patch touching anything but L0/L1 files, another proposal with the same id, or bytes that
    differ from an earlier seal of this proposal (a sealed proposal does not change: open a new id)."""
    p = read_proposal(md_path)
    if p["patch"] is None:
        raise ProposalError("%s: its patch %s does not exist" % (p["path"], os.path.basename(p["patch_path"])))
    files = parse_patch(p["patch"])
    split = split if split is not None else load_split(repo)
    outside = [f["path"] for f in files if not layer_of(f["path"], split)]
    if outside:
        raise ProposalError("%s changes %s: a rule proposal may change L0/L1 files only (%s, %s*.md or a constitution/"
                            "contract file of AGENTS-SPLIT.json); code changes go into NEXT-PR.md"
                            % (os.path.basename(p["patch_path"]), ", ".join(outside), ", ".join(L0_FILES), L1_DIR))
    sealed = sealed_of(p["body_sha256"], p["patch_sha256"])
    sides = side_paths(p["path"])
    if p["seal"] is not None:
        if p["seal"].get("sealed_sha256") == sealed:
            return dict(p["seal"], state="unchanged")
        raise ProposalError("%s was sealed with sha256 %s and has changed since; a sealed proposal does not change: "
                            "write a new proposal with a new id" % (p["meta"]["id"], p["seal"].get("sealed_sha256")))
    rdir = round_dir_of(p["path"])
    for other in find_proposals(rdir):
        if os.path.abspath(other) == p["path"]:
            continue
        try:
            o = read_proposal(other)
        except ProposalError:
            continue
        if o["meta"]["id"] == p["meta"]["id"]:
            raise ProposalError("id %s is also used by %s; every proposal needs its own id"
                                % (p["meta"]["id"], os.path.relpath(other, rdir)))
    round_rec = round_rec if round_rec is not None else load_round_rec(rdir)
    base = p["meta"].get("base_sha") or (round_rec or {}).get("base_sha")
    app = applies(repo, base, lane_head(repo, round_rec, p["lane"], head), p["patch"], files)
    rev = app["head_sha"] or app["base_sha"]
    layers = [layer_of(f["path"], split) for f in files]
    targets = []
    for f in files:
        data = file_at(repo, app["base_sha"], f["old"]) if repo and app["base_sha"] and f["old"] else None
        targets.append({"file": f["path"], "layer": layer_of(f["path"], split),
                        "sha256_at_base": _sha(data) if data is not None else None})
    aff = affects_lanes(files, round_rec, split)
    jev = {"state": "off", "lang": lang_of("\n".join(a for f in files for a in f["added"]))}
    if use_jev:
        existing = "\n\n".join((file_at(repo, rev, f["old"]) or b"").decode("utf-8", "replace")
                               for f in files if repo and rev and f["old"])
        jev = jev_scores(existing, files, jev_ask, apply_result(repo, rev, p["patch"], files))
    rec = {"format": SEAL_FORMAT, "version": 1, "id": p["meta"]["id"], "round": p["round"], "lane": p["lane"],
           "checkpoint": checkpoint or p["meta"].get("checkpoint"), "file": os.path.basename(p["path"]),
           "patch": os.path.basename(p["patch_path"]), "body_sha256": p["body_sha256"],
           "patch_sha256": p["patch_sha256"], "sealed_sha256": sealed, "sealed_at": _now(now),
           "layer": "+".join(sorted(set(layers))), "targets": targets,
           "applies": {"at_base": app["at_base"], "at_head": app["at_head"], "base_sha": app["base_sha"],
                       "head_sha": app["head_sha"], "detail": app["detail"]},
           "affects_lanes": [a["lane"] for a in aff], "affects": aff,
           "conflicts": conflicts_with(repo, rev, files), "jev": jev, "lint": lint(p["meta"], files, layers, p["text"]),
           "repo": os.path.abspath(repo) if repo else None}
    try:
        _write_json_new(sides["seal"], rec)
    except FileExistsError:
        raise ProposalError("%s was sealed by someone else just now; read %s" % (p["meta"]["id"], sides["seal"]))
    _set_front(p["path"], {"status": "sealed", "approved": "false", "approval": "pending", "sealed_sha256": sealed})
    return dict(rec, state="sealed")


def seal_lane(lane_dir, repo=None, checkpoint=None, use_jev=False, now=None, head=None):
    """Seal every proposal of one lane that is not sealed yet (`pai handoff seal` calls this once per
    checkpoint, R7-INB-007). Returns [{file, id, state, sealed_sha256 | problem}]; one bad proposal
    does not stop the others or the checkpoint."""
    out = []
    for md in sorted(_glob_proposals(os.path.join(lane_dir, "proposals"))):
        try:
            r = seal_proposal(md, repo, use_jev, now, head=head, checkpoint=checkpoint)
            out.append({"file": md, "id": r["id"], "state": r["state"], "sealed_sha256": r["sealed_sha256"]})
        except ProposalError as e:
            out.append({"file": md, "id": None, "state": "refused", "problem": str(e)})
    return out


# ---------------------------------------------------------------- decide (R7-INB-005, 006)

def _check_sealed(p):
    """(seal, sealed_sha256 now). ProposalError (and approval: stale) when the bytes changed."""
    seal = p["seal"]
    if not seal:
        raise ProposalError("%s is not sealed yet: `pai agents seal %s` (or the lane's next `pai handoff seal`)"
                            % (p["meta"]["id"], p["path"]))
    now_sealed = sealed_of(p["body_sha256"], p["patch_sha256"]) if p["patch"] is not None else None
    if now_sealed != seal.get("sealed_sha256"):
        what = [n for n, a, b in (("the note's body", p["body_sha256"], seal.get("body_sha256")),
                                  ("the patch", p["patch_sha256"], seal.get("patch_sha256"))) if a != b]
        _set_front(p["path"], {"approval": "stale"})
        raise ProposalError("%s: %s changed after sealing; marked approval: stale, nothing was approved"
                            % (p["meta"]["id"], " and ".join(what) or "the proposal"))
    return seal, now_sealed


def decide_proposal(md_path, action, expect_sha, by=None, reason=None, patch=None, via="cli", now=None):
    """Record the owner's decision on a sealed proposal, only if EXPECT_SHA (12+ hex) is a prefix of its
    sealed_sha256 (B4 §4). ACTION approve(d) | reject(ed) (needs REASON) | modify/modified (needs PATCH:
    the owner's edited patch, a path or bytes; stored as AGENTS-<topic>.owner.patch). DECISION.json is
    written once; the same decision again is `unchanged`. Returns {state, id, sealed_sha256, decision}."""
    decision = ACTIONS.get(action)
    if not decision:
        raise ProposalError("the action is approve, reject or modify, not %r" % action)
    if via not in ("cli", "web", "vault"):
        raise ProposalError("via is cli, web or vault")
    if not SHA_RE.match(expect_sha or ""):
        raise ProposalError("--expect-sha needs at least 12 hex digits of the sealed_sha256 you reviewed")
    if decision == "rejected" and not (reason or "").strip():
        raise ProposalError("reject needs --reason (what is wrong, so the next proposal can fix it)")
    if decision == "modified" and patch is None:
        raise ProposalError("modify needs --patch EDITED.patch (your version of the change)")
    h = _handoff()
    p = read_proposal(md_path)
    seal, sealed = _check_sealed(p)
    if not sealed.startswith(expect_sha):
        raise ProposalError("the sealed proposal %s has sha256 %s, not %s…: you did not review these bytes; nothing "
                            "was recorded" % (p["meta"]["id"], sealed, expect_sha))
    sides = side_paths(p["path"])
    owner_patch = owner_sha = None
    if decision == "modified":
        owner_patch = patch if isinstance(patch, bytes) else _read(patch, MAX_PATCH, "patch")
        files = parse_patch(owner_patch)
        sealed_targets = {t.get("file") for t in seal.get("targets") or []}
        outside = [f["path"] for f in files if not layer_of(f["path"]) and f["path"] not in sealed_targets]
        if outside:
            raise ProposalError("the edited patch changes %s: L0/L1 files only" % ", ".join(outside))
        owner_sha = _sha(owner_patch)
    if p["decision"]:
        prior = p["decision"]
        if prior.get("decision") == decision and prior.get("sealed_sha256") == sealed and (
                decision != "modified" or prior.get("patch_sha256") == owner_sha):
            return {"state": "unchanged", "id": p["meta"]["id"], "sealed_sha256": sealed, "decision": prior}
        raise ProposalError("%s was already %s at %s; a decision is recorded once (a later proposal supersedes it)"
                            % (p["meta"]["id"], prior.get("decision"), prior.get("at")))
    rec = {"format": DECISION_FORMAT, "version": 1, "id": p["meta"]["id"], "decision": decision,
           "by": _one_line(by or "owner", "--by"), "at": _now(now),
           "reason": _one_line(reason or "", "--reason") or None, "sealed_sha256": sealed,
           "patch_sha256": owner_sha or seal.get("patch_sha256"), "via": via}
    if decision == "modified":
        rec.update(original_sealed_sha256=sealed, original_patch_sha256=seal.get("patch_sha256"),
                   owner_patch=os.path.basename(sides["owner_patch"]))
        if os.path.exists(sides["owner_patch"]):
            with open(sides["owner_patch"], "rb") as f:
                if _sha(f.read()) != owner_sha:
                    raise ProposalError("%s exists with other bytes; nothing was recorded" % sides["owner_patch"])
        else:
            h._write_new(sides["owner_patch"], owner_patch)
    try:
        _write_json_new(sides["decision"], rec)
    except FileExistsError:
        raise ProposalError("%s was decided by someone else just now; read %s" % (p["meta"]["id"], sides["decision"]))
    _set_front(p["path"], {"status": decision, "approved": "true" if decision != "rejected" else "false",
                           "approval": decision})
    log_decision(p["path"], rec)
    return {"state": decision, "id": p["meta"]["id"], "sealed_sha256": sealed, "decision": rec}


def approve_from_vault(md_path, by=None, now=None):
    """`pai agents approve --from-vault`: the owner set `approved: true` in the note in Obsidian. The
    body and patch must still have the sealed sha256 (SEAL.json and the note's sealed_sha256), else the
    note is marked approval: stale and nothing is approved (as pai handoff approve --from-vault)."""
    p = read_proposal(md_path)
    if p["meta"].get("approved") != "true":
        return {"state": "not-approved", "id": p["meta"]["id"], "sealed_sha256": (p["seal"] or {}).get("sealed_sha256")}
    seal, sealed = _check_sealed(p)
    if p["meta"].get("sealed_sha256") not in (None, sealed):
        _set_front(p["path"], {"approval": "stale"})
        raise ProposalError("%s: the note's sealed_sha256 is not the seal's; marked approval: stale, nothing was "
                            "approved" % p["meta"]["id"])
    return decide_proposal(md_path, "approved", sealed, by=by or "owner (vault)", via="vault", now=now)


# ---------------------------------------------------------------- the inbox (R7-INB-008)

def _glob_proposals(d):
    try:
        names = os.listdir(d)
    except OSError:
        return []
    return [os.path.join(d, n) for n in names if n.startswith("AGENTS-") and n.endswith(".md")]


def find_proposals(round_dir):
    out = []
    try:
        lanes = sorted(os.listdir(round_dir))
    except OSError:
        return []
    for ln in lanes:
        d = os.path.join(round_dir, ln, "proposals")
        if os.path.isdir(d) and not os.path.islink(os.path.join(round_dir, ln)):
            out += _glob_proposals(d)
    return sorted(out)


def _round_dir(arg):
    """A round folder from a folder or its ROUND.json."""
    arg = os.path.abspath(os.path.expanduser(arg))
    return os.path.dirname(arg) if arg.endswith(".json") else arg


def _title(p):
    t = p["meta"].get("title") or p["topic"].replace("-", " ").replace("_", " ")
    return re.sub(r"[*\n\r]", "", t).strip()[:80] or p["meta"]["id"]


def _section(text, name):
    for n, body in _handoff().sections(text):
        if n == name:
            return body.strip()
    return ""


def _merged_ids(round_rec, round_dir):
    """{proposal id: RULES-LOG line} of the merged versions (R7-INB-014)."""
    out = {}
    for rec in read_log(log_path(round_dir, round_rec)):
        if rec.get("event") == "merged":
            for i in rec.get("proposals") or []:
                out[i] = rec
    return out


def proposal_entry(md, round_dir, merged=None):
    """One inbox row (B4 §6) for a proposal note, or ("unsealed", row) when it has no seal yet."""
    p = read_proposal(md)
    rel = os.path.relpath(p["path"], round_dir)
    if not p["seal"]:
        return "unsealed", {"file": rel, "id": p["meta"]["id"], "lane": p["lane"], "why": "no checkpoint sealed it yet "
                            "(`pai handoff seal` of the lane, or `pai agents seal FILE`)"}
    seal, dec = p["seal"], p["decision"]
    now = sealed_of(p["body_sha256"], p["patch_sha256"]) if p["patch"] is not None else None
    if dec:
        status = dec.get("decision")
    elif now != seal.get("sealed_sha256"):
        status = "stale"
    else:
        status = "sealed"
    if merged and p["meta"]["id"] in merged and status in ("approved", "modified"):
        status = "merged"
    shown = p["patch"] or b""
    if dec and dec.get("decision") == "modified":
        op = side_paths(p["path"])["owner_patch"]
        if os.path.isfile(op):
            with open(op, "rb") as f:
                shown = f.read()
    diff = shown.decode("utf-8", "replace")
    return "proposal", {
        "id": p["meta"]["id"], "lane": p["lane"], "status": status, "layer": seal.get("layer"), "title": _title(p),
        "targets": [t.get("file") for t in seal.get("targets") or []], "file": rel,
        "sealed_sha256": seal.get("sealed_sha256"), "sealed_at": seal.get("sealed_at"), "checkpoint": seal.get("checkpoint"),
        "why": _section(p["text"], "Why")[:2000], "change": _section(p["text"], "Change")[:2000],
        "if_rejected": _section(p["text"], "If rejected")[:1000],
        "diff": diff[:DIFF_SHOWN], "diff_truncated": len(diff) > DIFF_SHOWN, "diff_is": "owner patch" if
        dec and dec.get("decision") == "modified" else "worker patch",
        "affects_lanes": seal.get("affects_lanes") or [], "affects": seal.get("affects") or [],
        "conflicts": seal.get("conflicts") or [], "jev": seal.get("jev") or {}, "lint": seal.get("lint") or [],
        "applies": {k: (seal.get("applies") or {}).get(k) for k in ("at_base", "at_head")},
        "decision": dec, "merged": (merged or {}).get(p["meta"]["id"], {}).get("version") if merged else None,
        "decision_sheet": "DECISIONS.md#%s" % p["meta"]["id"],
        "approve": "pai agents approve \"%s\" --expect-sha %s" % (p["path"], (seal.get("sealed_sha256") or "")[:16])}


def _order(e):
    """Undecided first; within that: JEV conflict high first, more lanes first, older first (B4 §6)."""
    c = (e.get("jev") or {}).get("conflict")
    return (e["status"] not in ("sealed", "stale"), -(c if isinstance(c, (int, float)) else -1),
            -len(e.get("affects_lanes") or []), e.get("sealed_at") or "", e["id"])


def inbox(round_dir):
    """Every AGENTS proposal of a round (B4 §6): sealed ones with their diff, seal and decision, in review
    order, and the ones nobody sealed yet. Reads only."""
    round_dir = _round_dir(round_dir)
    rr = load_round_rec(round_dir)
    merged = _merged_ids(rr, round_dir)
    props, unsealed = [], []
    for md in find_proposals(round_dir):
        try:
            kind, row = proposal_entry(md, round_dir, merged)
        except ProposalError as e:
            kind, row = "unsealed", {"file": os.path.relpath(md, round_dir), "id": None, "why": str(e)}
        (props if kind == "proposal" else unsealed).append(row)
    props.sort(key=_order)
    counts = {k: 0 for k in ("sealed", "stale", "approved", "rejected", "modified", "merged")}
    for e in props:
        counts[e["status"]] = counts.get(e["status"], 0) + 1
    counts["unsealed"] = len(unsealed)
    return {"format": INBOX_FORMAT, "version": 1, "round": (rr or {}).get("round") or os.path.basename(round_dir),
            "round_dir": round_dir, "proposals": props, "unsealed": unsealed, "counts": counts}


def render_inbox_note(doc, page=None):
    """AGENTS-INBOX.md: the vault's overview (a view; the state is in each proposal's own files)."""
    c = doc["counts"]
    out = ["---", "generator: pai agents inbox --write-vault", "format: pai-agents-inbox-view/1", "round: %s" % doc["round"],
           "open: %d" % (c.get("sealed", 0) + c.get("stale", 0)), "updated: %s" % _now(), "---", "",
           "# AGENTS 提议：%s" % doc["round"], "",
           "生成的视图（`pai agents inbox --write-vault`）；改这里不改任何东西。状态在每条提议自己的 .md / .SEAL.json / "
           ".DECISION.json 里。批、拒、改都在网页上做（%s），或用终端命令；在 Obsidian 里只看（D4=A）。"
           % (page or "`pai worktree web` 的 /rules 页"), "",
           "待决 %d · 已批 %d · 已改 %d · 已拒 %d · 已合并 %d · 未封存 %d" % (
               c.get("sealed", 0) + c.get("stale", 0), c.get("approved", 0), c.get("modified", 0), c.get("rejected", 0),
               c.get("merged", 0), c.get("unsealed", 0)), "",
           "| 状态 | id | lane | 层 | 改哪里 | 影响的 lane | JEV 冲突 / 歧义（语言） | sealed sha256 | 说明 |",
           "|---|---|---|---|---|---|---|---|---|"]

    def cell(s):
        return str(s if s not in (None, "") else "-").replace("|", "\\|").replace("\n", " ")
    for e in doc["proposals"]:
        j = e.get("jev") or {}
        js = "%.2f / %.2f（%s）" % (j["conflict"], j["ambiguity"], j.get("lang")) if j.get("state") == "ok" else \
            "-（%s）" % (j.get("state") or "off")
        out.append("| %s | %s | %s | %s | %s | %s | %s | `%s` | [[%s]] |" % tuple(cell(x) for x in (
            e["status"], e["id"], e["lane"], e["layer"], ", ".join(e["targets"]), ", ".join(e["affects_lanes"]), js,
            (e["sealed_sha256"] or "")[:16], e["file"][:-3] if e["file"].endswith(".md") else e["file"])))
    for u in doc["unsealed"]:
        out.append("| unsealed | %s | - | - | - | - | - | - | %s |" % (cell(u.get("id")), cell(u["why"])))
    out += ["", "JEV 分只用来排序，从不决定批不批；中文和英文的分不放在一起比（JEV-QUESTIONS.md §4）。", ""]
    return "\n".join(out)


def write_inbox_note(round_dir, doc=None, page=None):
    doc = doc or inbox(round_dir)
    path = os.path.join(_round_dir(round_dir), INBOX_NOTE)
    _handoff()._replace(path, render_inbox_note(doc, page).encode("utf-8"))
    return path


# ---------------------------------------------------------------- decision sheet entries (R7-INB-009)

def decision_entries(inbox_doc):
    """`pai decide` blocks (decide.parse reads them) for every sealed, undecided proposal (B4 §4). Answering the
    sheet item is not an approval (C3 A-6): the approval is `pai agents approve … --expect-sha`, or the page's
    button, which does both."""
    out = []
    for e in inbox_doc.get("proposals") or []:
        if e["status"] != "sealed":
            continue
        j = e.get("jev") or {}
        jtxt = ("JEV 冲突 %.2f、歧义 %.2f（%s，只作排序参考）" % (j["conflict"], j["ambiguity"], j.get("lang"))
                if j.get("state") == "ok" else "无 JEV 分")
        app = e.get("applies") or {}
        out.append("\n".join([
            "- [ ] **%s %s**：%s 提议改 %s（%s）" % (e["id"], e["title"], e["lane"], ", ".join(e["targets"]), e["layer"]),
            "  - 问题：批准这条 AGENTS 提议吗？理由见 %s 的 Why" % e["file"],
            "  - 选项：A 批准；B 拒绝（要写理由）；C 修改（给出你改过的 patch）",
            "  - 取舍：影响 lane %s；与现有规则冲突 %d 条；base 上能打 %s、head 上能打 %s；%s" % (
                ", ".join(e["affects_lanes"]) or "无", len(e["conflicts"]), app.get("at_base"), app.get("at_head"), jtxt),
            "  - 推荐：由 mastermind 填写（工具不推荐）",
            "  - 默认：不改规则，提议留在收件箱（C3 A-14）",
            "  - 阻塞：无",
            "  - 批准方式：勾这一项不等于批准；在网页 /rules 上点“批准”，或 pai agents approve \"%s\" --expect-sha %s"
            % (e["file"], (e["sealed_sha256"] or "")[:16])]))
    return out


def write_decisions(round_dir, inbox_doc=None, write=False):
    """Append the entries whose id is not in <round>/DECISIONS.md yet. Returns (added ids, new text)."""
    import decide
    round_dir = _round_dir(round_dir)
    inbox_doc = inbox_doc or inbox(round_dir)
    path = os.path.join(round_dir, "DECISIONS.md")
    text = ""
    if os.path.isfile(path):
        text = decide.read(path)[1]
    have = {d["id"] for d in decide.parse(text)}
    new = [b for b in decision_entries(inbox_doc) if re.match(r"- \[ \] \*\*(\S+)", b).group(1) not in have]
    if not new:
        return [], text
    head = "" if text else "# 决策单 %s\n\n" % inbox_doc.get("round")
    sep = "" if not text or text.endswith("\n\n") else ("\n" if text.endswith("\n") else "\n\n")
    out = head + text + sep + "## AGENTS 提议（pai agents inbox --decisions）\n\n" + "\n\n".join(new) + "\n"
    if write:
        if os.path.isfile(path) and decide.read(path)[1] != text:
            raise ProposalError("%s changed while writing; nothing was written" % path)
        _handoff()._replace(path, out.encode("utf-8"))
    return [re.match(r"- \[ \] \*\*(\S+)", b).group(1) for b in new], out


# ---------------------------------------------------------------- PR plan (R7-INB-013)

def _hunk_ranges(files):
    out = {}
    for f in files:
        for h in f["hunks"]:
            out.setdefault(f["old"] or f["new"], []).append((h["old_start"], h["old_start"] + max(h["old_len"], 1) - 1))
    return out


def _approved(round_dir):
    """[(entry, patch bytes, parsed files, md path)] of approved/modified proposals whose bytes still match."""
    out, refused = [], []
    for md in find_proposals(round_dir):
        try:
            p = read_proposal(md)
        except ProposalError as e:
            refused.append({"id": None, "file": os.path.relpath(md, round_dir), "why": str(e)})
            continue
        dec = p["decision"]
        if not dec or dec.get("decision") not in ("approved", "modified"):
            continue
        try:
            _check_sealed(p)
        except ProposalError as e:
            refused.append({"id": p["meta"]["id"], "why": str(e)})
            continue
        if dec.get("sealed_sha256") != p["seal"].get("sealed_sha256"):
            refused.append({"id": p["meta"]["id"], "why": "DECISION.json names another sealed_sha256"})
            continue
        data = p["patch"]
        if dec["decision"] == "modified":
            op = side_paths(p["path"])["owner_patch"]
            data = _read(op, MAX_PATCH, "owner patch")
            if _sha(data) != dec.get("patch_sha256"):
                refused.append({"id": p["meta"]["id"], "why": "the owner patch changed after the decision"})
                continue
        out.append((p, data, parse_patch(data), md))
    return out, refused


def commit_message(p, dec):
    why = _section(p["text"], "Why").split("\n\n")[0].replace("\n", " ").strip()
    first = "rules: %s (%s)" % (_title(p), p["meta"]["id"])
    if len(first) > 72:
        first = first[:69].rstrip() + "..."
    lines = [first, ""]
    import textwrap
    if why:
        lines += textwrap.wrap(why, 72) + [""]
    lines += ["Proposal %s, %s by %s at %s (via %s)." % (p["meta"]["id"], dec["decision"], dec.get("by"), dec.get("at"),
                                                         dec.get("via")),
              "sealed_sha256 %s" % dec["sealed_sha256"]]
    if dec["decision"] == "modified":
        lines.append("owner patch sha256 %s" % dec["patch_sha256"])
    return "\n".join(lines) + "\n"


def prplan(round_dir, repo, base=None, write=False, now=None):
    """The PR plan for the round's approved / modified proposals (B4 §5). In a temporary clone (the repository is
    only read): sorted by base_sha and sealed time, each proposal is `git apply --check`ed and committed on its own,
    one commit per proposal; two proposals changing the same lines of a file are a conflict and both stay out (the
    owner picks one). Returns pai-agents-pr-plan/1; with write=True also <round>/AGENTS-PR-PLAN.json. The owner runs
    the steps (git apply, `pai worktree preview`, `pai worktree publish`); pai never pushes from here."""
    round_dir = _round_dir(round_dir)
    rr = load_round_rec(round_dir) or {}
    rid = rr.get("round") or os.path.basename(round_dir)
    plan = {"format": PRPLAN_FORMAT, "version": 1, "round": rid, "generated": _now(now), "repo": None, "base": None,
            "base_sha": None, "branch": "rules/%s" % rid, "commits": [], "refused": [], "conflicts": [], "steps": [],
            "pr": None}
    if not repo or not rev_sha(repo, "HEAD"):
        raise ProposalError("prplan needs the repository (--repo PATH) to check the patches against")
    repo = os.path.abspath(repo)
    base = base or rr.get("base_branch") or "main"
    base_sha = rev_sha(repo, base)
    if not base_sha:
        raise ProposalError("%s is not a commit of %s; give --base" % (base, repo))
    plan.update(repo=repo, base=base, base_sha=base_sha)
    items, refused = _approved(round_dir)
    plan["refused"] += refused
    items.sort(key=lambda t: (t[0]["meta"].get("base_sha") or "", (t[0]["seal"] or {}).get("sealed_at") or "",
                              t[0]["meta"]["id"]))
    # conflicts: two proposals touching overlapping old lines of the same file
    ranges = [(t[0]["meta"]["id"], _hunk_ranges(t[2])) for t in items]
    bad = set()
    for i in range(len(ranges)):
        for j in range(i + 1, len(ranges)):
            for f, rs in ranges[i][1].items():
                for a in rs:
                    for b in ranges[j][1].get(f, []):
                        if a[0] <= b[1] and b[0] <= a[1]:
                            plan["conflicts"].append({"ids": [ranges[i][0], ranges[j][0]], "file": f,
                                                      "lines": [max(a[0], b[0]), min(a[1], b[1])],
                                                      "why": "both change these lines; approve one, reject or modify the "
                                                             "other, then plan again"})
                            bad |= {ranges[i][0], ranges[j][0]}
    tmp = tempfile.mkdtemp(prefix="pai-agents-prplan-")
    try:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_AUTHOR_NAME="pai prplan", GIT_AUTHOR_EMAIL="prplan@pai.invalid", GIT_COMMITTER_NAME="pai prplan",
                   GIT_COMMITTER_EMAIL="prplan@pai.invalid", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        clone = os.path.join(tmp, "copy")

        def g(*a, input=None):
            return subprocess.run(["git", "-C", clone] + list(a), input=input, capture_output=True, env=env, timeout=120)
        r = subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", repo, clone], capture_output=True, env=env,
                           timeout=300)
        if r.returncode:
            raise ProposalError("cannot make a temporary copy of %s: %s" % (repo, r.stderr.decode("utf-8", "replace")[:300]))
        g("checkout", "-q", "--detach", base_sha)
        for p, data, files, md in items:
            pid = p["meta"]["id"]
            if pid in bad:
                continue
            chk = g("apply", "--check", "-", input=data)
            if chk.returncode:
                plan["refused"].append({"id": pid, "why": "does not apply on %s after the commits before it: %s" % (
                    base_sha[:12], chk.stderr.decode("utf-8", "replace").strip()[:300])})
                continue
            g("apply", "--index", "-", input=data)
            msg = commit_message(p, p["decision"])
            paths = sorted({f["path"] for f in files})
            c = g("commit", "-q", "--no-verify", "-F", "-", input=msg.encode("utf-8"))
            if c.returncode:
                plan["refused"].append({"id": pid, "why": "commit failed in the copy: %s" % c.stderr.decode()[:300]})
                g("reset", "-q", "--hard")
                continue
            sha = g("rev-parse", "HEAD").stdout.decode().strip()
            tree = g("rev-parse", "HEAD^{tree}").stdout.decode().strip()
            dec = p["decision"]
            patch_file = side_paths(p["path"])["owner_patch"] if dec["decision"] == "modified" else p["patch_path"]
            plan["commits"].append({
                "id": pid, "lane": p["lane"], "title": _title(p), "decision": dec["decision"], "by": dec.get("by"),
                "at": dec.get("at"), "sealed_sha256": dec["sealed_sha256"], "patch_sha256": _sha(data),
                "patch_file": patch_file, "git_add": paths, "message": msg, "copy_commit": sha, "copy_tree": tree,
                "affects_lanes": (p["seal"] or {}).get("affects_lanes") or [], "why": _section(p["text"], "Why")[:600]})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    found = []
    try:
        import publish_check
        for c in plan["commits"]:
            found += ["%s: %s" % (c["id"], f) for f in _text_findings(publish_check, c["message"])]
    except ImportError:
        pass
    plan["publish_check"] = found or "ok"
    if plan["commits"]:
        ids = [c["id"] for c in plan["commits"]]
        body = ["AGENTS rule changes approved by the owner in round %s, one commit per proposal." % rid, ""]
        for c in plan["commits"]:
            body += ["### %s %s" % (c["id"], c["title"]), "",
                     "- %s by %s at %s; sealed_sha256 `%s`" % (c["decision"], c["by"], c["at"], c["sealed_sha256"]),
                     "- lanes affected: %s" % (", ".join(c["affects_lanes"]) or "none"), "", c["why"] or "(no Why)", ""]
        body.append("After merging: `pai agents log %s --merged <merge sha>` and `pai round l2 LANE --write` for each lane "
                    "(the L2 marks itself stale when L0 changes)." % rid)
        plan["pr"] = {"title": ("rules: %d AGENTS change(s) from %s" % (len(ids), rid))[:72], "body": "\n".join(body),
                      "draft": True}
        q = lambda s: "'" + str(s).replace("'", "'\\''") + "'"  # noqa: E731
        steps = ["# in a clean worktree of %s, on a new branch from %s:" % (repo, base),
                 "git -C WORKTREE switch -c %s %s" % (plan["branch"], base_sha)]
        for n, c in enumerate(plan["commits"], 1):
            steps += ["# %d/%d %s" % (n, len(plan["commits"]), c["id"]),
                      "git -C WORKTREE apply %s" % q(c["patch_file"]),
                      "pai worktree preview WORKTREE %s --title %s --message-file MSG-%s.txt --branch %s --base %s --out "
                      "PLAN-%s.json" % (" ".join("--path " + q(x) for x in c["git_add"]), q(plan["pr"]["title"]), c["id"],
                                        plan["branch"], base, c["id"]),
                      "pai worktree publish PLAN-%s.json --yes --draft" % c["id"]]
        plan["steps"] = steps
    if write:
        path = os.path.join(round_dir, PR_PLAN_NAME)
        _handoff()._replace(path, (json.dumps(plan, indent=1, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8"))
        for c in plan["commits"]:
            _handoff()._replace(os.path.join(round_dir, "MSG-%s.txt" % c["id"]), c["message"].encode("utf-8"))
        plan["written"] = path
    return plan


def _text_findings(publish_check, message):
    """The publication check's findings (AI attribution, session links) for one commit message."""
    return ["line %d: %s" % (f["line"], f["rule"]) for f in publish_check.check_text("message", message)]


# ---------------------------------------------------------------- RULES-LOG, versions and revert (R7-INB-014)

def log_path(round_dir, round_rec=None):
    """<vault>/Agent Inbox/_agents/<project>/RULES-LOG.jsonl (B4 §1). The vault is ROUND.json's, else two levels
    above the round folder; the project is ROUND.json's, else `default`."""
    rr = round_rec or {}
    inbox_dir = os.path.dirname(_round_dir(round_dir))
    proj = rr.get("project") or "default"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", proj):
        proj = "default"
    return os.path.join(inbox_dir, "_agents", proj, LOG_NAME)


def read_log(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict):
                    out.append(rec)
    except FileNotFoundError:
        pass
    return out


def append_log(path, rec):
    """One JSON line, append-only, flushed and fsynced."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    line = json.dumps(rec, sort_keys=True, ensure_ascii=False) + "\n"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, line.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    return rec


def log_merged(round_dir, repo, merge_sha, plan_file=None, by=None, now=None):
    """`pai agents log ROUND --merged SHA`: record a new rules version for the commits of AGENTS-PR-PLAN.json that
    MERGE_SHA contains (each commit's added lines are looked for in the targets at MERGE_SHA). Refuses when none
    is there. Returns the log line."""
    round_dir = _round_dir(round_dir)
    rr = load_round_rec(round_dir) or {}
    plan = _load_json(plan_file or os.path.join(round_dir, PR_PLAN_NAME))
    if not plan or plan.get("format") != PRPLAN_FORMAT:
        raise ProposalError("no PR plan: run `pai agents prplan` first (%s)" % (plan_file or PR_PLAN_NAME))
    sha = rev_sha(repo, merge_sha) if repo else None
    if not sha:
        raise ProposalError("%s is not a commit of %s" % (merge_sha, repo))
    path = log_path(round_dir, rr)
    prior = read_log(path)
    done = {i for r in prior if r.get("event") == "merged" for i in r.get("proposals") or []}
    ids, missing, after = [], [], {}
    for c in plan["commits"]:
        if c["id"] in done:
            continue
        try:
            with open(c["patch_file"], "rb") as f:
                files = parse_patch(f.read())
        except (OSError, ProposalError) as e:
            missing.append({"id": c["id"], "why": str(e)})
            continue
        ok = True
        for fl in files:
            data = file_at(repo, sha, fl["path"]) if fl["new"] else None
            text = (data or b"").decode("utf-8", "replace")
            if fl["new"] is None:
                ok = ok and data is None
            elif data is None or any(a and a not in text for a in fl["added"]):
                ok = False
            if data is not None:
                after[fl["path"]] = _sha(data)
        (ids.append(c["id"]) if ok else missing.append({"id": c["id"], "why": "its lines are not in %s" % sha[:12]}))
    if not ids:
        raise ProposalError("%s contains none of the planned rule commits (%s)" % (
            sha[:12], "; ".join("%s: %s" % (m["id"], m["why"]) for m in missing) or "all are logged already"))
    version = 1 + max([r.get("version") or 0 for r in prior if r.get("event") == "merged"] or [0])
    rec = {"format": "pai-rules-log", "event": "merged", "version": version, "at": _now(now), "round": plan["round"],
           "by": by or "owner", "proposals": ids, "sealed": {c["id"]: c["sealed_sha256"] for c in plan["commits"]
                                                              if c["id"] in ids},
           "patches": {c["id"]: c["patch_file"] for c in plan["commits"] if c["id"] in ids},
           "merge_sha": sha, "l0_sha256_after": after, "not_found": missing}
    return append_log(path, rec)


def log_decision(md_path, rec):
    """A `decision` line in RULES-LOG.jsonl for every approve / reject / modify (B4 §1)."""
    rd = round_dir_of(md_path)
    rr = load_round_rec(rd) or {}
    try:
        append_log(log_path(rd, rr), {"format": "pai-rules-log", "event": "decision", "at": rec["at"], "round": rr.get(
            "round") or os.path.basename(rd), "id": rec["id"], "decision": rec["decision"], "by": rec["by"],
            "sealed_sha256": rec["sealed_sha256"], "via": rec["via"]})
    except OSError:
        pass  # the decision itself is DECISION.json; the log is a convenience


def invert_patch(data):
    """The reverse of a unified diff (old and new sides swapped)."""
    out = []
    lines = data.decode("utf-8").replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
            old, new = ln[4:], lines[i + 1][4:]
            o = "a/" + new[2:] if new.startswith("b/") else new
            n = "b/" + old[2:] if old.startswith("a/") else old
            out += ["--- " + o, "+++ " + n]
            i += 2
            continue
        m = HUNK_RE.match(ln)
        if m:
            out.append("@@ -%s,%s +%s,%s @@%s" % (m.group(3), m.group(4) or "1", m.group(1), m.group(2) or "1",
                                                  ln[m.end():]))
        elif ln.startswith("+") and not ln.startswith("+++"):
            out.append("-" + ln[1:])
        elif ln.startswith("-") and not ln.startswith("---"):
            out.append("+" + ln[1:])
        elif ln.startswith(("diff --git", "index ", "new file mode", "deleted file mode")):
            pass  # git apply does not need them; dropping them avoids stale blob ids
        else:
            out.append(ln)
        i += 1
    return "\n".join(out).encode("utf-8")


def revert(round_dir, version, repo=None, lane="owner", now=None):
    """`pai agents revert VERSION`: a NEW proposal (lane folder LANE) whose patch undoes that version's changes, newest
    proposal first. Nothing in the repository changes; the proposal goes through seal / approve / prplan like any
    other (B4 §5). Sealed at once when REPO is given."""
    round_dir = _round_dir(round_dir)
    rr = load_round_rec(round_dir) or {}
    lines = [r for r in read_log(log_path(round_dir, rr)) if r.get("event") == "merged" and r.get("version") == version]
    if not lines:
        raise ProposalError("RULES-LOG.jsonl has no merged version %s" % version)
    rec = lines[-1]
    parts = []
    for pid in reversed(rec["proposals"]):
        try:
            with open(rec["patches"][pid], "rb") as f:
                parts.append(invert_patch(f.read()))
        except (OSError, KeyError) as e:
            raise ProposalError("cannot read the patch of %s (%s)" % (pid, e))
    data = b"\n".join(x.rstrip(b"\n") for x in parts) + b"\n"
    parse_patch(data)
    d = os.path.join(round_dir, lane, "proposals")
    os.makedirs(d, exist_ok=True)
    short = (rr.get("round") or os.path.basename(round_dir)).split("-")[0]
    used = set()
    for md in find_proposals(round_dir):
        try:
            used.add(read_proposal(md)["meta"]["id"])
        except ProposalError:
            pass
    n = 1
    while "%s-OWN-P%03d" % (short, n) in used:
        n += 1
    pid, topic = "%s-OWN-P%03d" % (short, n), "revert-v%d" % version
    md = os.path.join(d, "AGENTS-%s.md" % topic)
    if os.path.exists(md):
        raise ProposalError("%s exists already" % md)
    layers = sorted({layer_of(f["path"]) or "L1" for f in parse_patch(data)})
    _handoff()._write_new(os.path.join(d, "AGENTS-%s.patch" % topic), data)
    _handoff()._write_new(md, ("---\nformat: %s\nid: %s\nstatus: draft\napproved: false\nround: %s\nlane: %s\n"
                               "author: owner (pai agents revert)\nlayer: %s\ntargets: %s\nbase_sha: %s\npatch: AGENTS-%s.patch\n"
                               "created: %s\ntitle: revert rules version %d\n---\n\n## Why\nUndo rules version %d (%s, "
                               "merge %s).\n\n## Change\nThe reverse of %s.\n\n## Affected lanes\nrecomputed at seal\n\n"
                               "## Conflicts\nnone known\n\n## If rejected\nVersion %d stays.\n" % (
                                   FORMAT, pid, rr.get("round") or os.path.basename(round_dir), lane, "+".join(layers),
                                   ", ".join(sorted({f["path"] for f in parse_patch(data)})), rec["merge_sha"], topic,
                                   _now(now), version, version, ", ".join(rec["proposals"]), rec["merge_sha"][:12],
                                   ", ".join(rec["proposals"]), version)).encode("utf-8"))
    out = {"file": md, "id": pid, "sealed": None}
    if repo:
        out["sealed"] = seal_proposal(md, repo, head=rec["merge_sha"])
    append_log(log_path(round_dir, rr), {"format": "pai-rules-log", "event": "revert-proposed", "at": _now(now),
                                         "version": version, "proposal": pid, "file": md})
    return out


# ---------------------------------------------------------------- command line

def parser():
    ap = argparse.ArgumentParser(prog="pai agents", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    se = sub.add_parser("seal", help="check a proposal (L0/L1 only, applies, affected lanes) and freeze its sha256")
    se.add_argument("file", help="AGENTS-<topic>.md")
    se.add_argument("--repo", help="the repository to run git apply --check against (default: none, not checked)")
    se.add_argument("--head", help="the revision to check besides base_sha (default: the repository's HEAD)")
    se.add_argument("--jev", action="store_true", help="ask JEV for ambiguity and conflict scores (ordering only)")
    for verb in ("approve", "reject", "modify"):
        d = sub.add_parser(verb, help="%s a sealed proposal, only if it still has the sha256 you reviewed" % verb)
        d.add_argument("file", help="AGENTS-<topic>.md")
        d.add_argument("--expect-sha", metavar="SHA256", help="the sealed_sha256 you reviewed (12+ hex)")
        d.add_argument("--by", help="who decides (default: owner)")
        d.add_argument("--reason", required=verb == "reject", help="why (required to reject)")
        if verb == "approve":
            d.add_argument("--from-vault", action="store_true", help="you set `approved: true` in the note (Obsidian)")
        if verb == "modify":
            d.add_argument("--patch", required=True, metavar="EDITED.patch", help="your edited version of the patch")
    ib = sub.add_parser("inbox", help="every proposal of a round: sealed first by risk, then unsealed")
    ib.add_argument("round_dir", help="<vault>/Agent Inbox/<ROUND> (or its ROUND.json)")
    ib.add_argument("--json", action="store_true")
    ib.add_argument("--write-vault", action="store_true", help="also write <ROUND>/AGENTS-INBOX.md (a view for Obsidian)")
    ib.add_argument("--decisions", action="store_true", help="the decision sheet entries of the sealed proposals "
                    "(preview; --write appends the new ones to <ROUND>/DECISIONS.md)")
    ib.add_argument("--write", action="store_true")
    pp = sub.add_parser("prplan", help="the PR plan of the approved proposals, one commit each, checked in a temporary "
                        "copy (writes <ROUND>/AGENTS-PR-PLAN.json with --write)")
    pp.add_argument("round_dir")
    pp.add_argument("--repo", required=True, help="the repository the rules live in")
    pp.add_argument("--base", help="the branch or commit to build on (default: ROUND.json's base_branch, else main)")
    pp.add_argument("--write", action="store_true")
    pp.add_argument("--json", action="store_true")
    lg = sub.add_parser("log", help="RULES-LOG.jsonl: show it, or record the merge of the PR plan as a new version")
    lg.add_argument("round_dir")
    lg.add_argument("--merged", metavar="SHA", help="the merge commit that contains the planned rule commits")
    lg.add_argument("--repo", help="the repository (needed with --merged)")
    lg.add_argument("--by")
    rv = sub.add_parser("revert", help="a new proposal that undoes a merged rules version (goes through the inbox)")
    rv.add_argument("round_dir")
    rv.add_argument("version", type=int)
    rv.add_argument("--repo", help="seal the new proposal against this repository at once")
    return ap


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "notes":  # review notes: list, draft the next step's input, mark used (R7-INB-031)
        import review_notes
        return review_notes.main(argv[1:])
    if argv and argv[0] == "vault":  # the rules notes in Obsidian (R7-INB-017)
        import rules_vault
        return rules_vault.main(argv[1:])
    if argv and argv[0] == "plan":  # the split plan is the agents lane's (swarm/agents_plan.py)
        import agents_plan
        return agents_plan.main(argv[1:])
    a = parser().parse_args(argv)
    try:
        if a.cmd == "seal":
            r = seal_proposal(a.file, a.repo, a.jev, head=a.head)
            for w in r.get("lint") or []:
                print("%-5s %s" % (w["level"], w["message"]))
            app = r["applies"]
            print("%-9s %s %s" % (r["state"], r["id"], r["file"]))
            print("sha256    %s" % r["sealed_sha256"])
            print("applies   base %s, head %s" % (app["at_base"], app["at_head"]))
            print("lanes     %s" % (", ".join(r["affects_lanes"]) or "-"))
            j = r.get("jev") or {}
            if j.get("state") == "ok":
                print("jev       ambiguity %.2f, conflict %.2f (%s; a hint for ordering, never a gate)"
                      % (j["ambiguity"], j["conflict"], j["lang"]))
            print("approve   pai agents approve \"%s\" --expect-sha %s" % (os.path.abspath(a.file), r["sealed_sha256"][:16]))
            return 0
        if a.cmd == "inbox":
            doc = inbox(a.round_dir)
            if a.decisions:
                added, text = write_decisions(a.round_dir, doc, a.write)
                print(("appended %s to DECISIONS.md" if a.write else "preview (add --write): would append %s")
                      % (", ".join(added) or "nothing (every sealed proposal is on the sheet already)"))
                if not a.write:
                    print("\n\n".join(b for b in decision_entries(doc) if re.match(r"- \[ \] \*\*(\S+)", b).group(1) in added))
                return 0
            if a.write_vault:
                print("wrote %s" % write_inbox_note(a.round_dir, doc))
            print(json.dumps(doc, indent=1, ensure_ascii=False) if a.json else render_inbox(doc))
            return 0
        if a.cmd == "prplan":
            plan = prplan(a.round_dir, a.repo, a.base, a.write)
            if a.json:
                print(json.dumps(plan, indent=1, ensure_ascii=False))
                return 0
            for c in plan["commits"]:
                print("commit    %s %s (%s; %s)" % (c["id"], c["title"], c["decision"], ", ".join(c["git_add"])))
            for c in plan["conflicts"]:
                print("CONFLICT  %s: %s lines %d-%d" % (" vs ".join(c["ids"]), c["file"], c["lines"][0], c["lines"][1]))
            for r in plan["refused"]:
                print("refused   %s: %s" % (r.get("id") or r.get("file"), r["why"]))
            print("\n".join(plan["steps"]) or "(nothing approved to plan)")
            if plan.get("written"):
                print("wrote %s" % plan["written"])
            return 1 if plan["conflicts"] and not plan["commits"] else 0
        if a.cmd == "log":
            rd = _round_dir(a.round_dir)
            if a.merged:
                r = log_merged(rd, a.repo, a.merged, by=a.by)
                print("version %d: %s merged in %s" % (r["version"], ", ".join(r["proposals"]), r["merge_sha"][:12]))
                print("next: pai round l2 LANE --write for every lane (L0 changed; the rules page shows them stale)")
                return 0
            for r in read_log(log_path(rd, load_round_rec(rd))):
                print(json.dumps(r, ensure_ascii=False, sort_keys=True))
            return 0
        if a.cmd == "revert":
            r = revert(a.round_dir, a.version, a.repo)
            print("proposal  %s %s%s" % (r["id"], r["file"], " (sealed %s)" % r["sealed"]["sealed_sha256"][:16]
                                          if r["sealed"] else " (not sealed yet: pai agents seal FILE --repo PATH)"))
            return 0
        if getattr(a, "from_vault", False):
            r = approve_from_vault(a.file, a.by)
            if r["state"] == "not-approved":
                print("pai agents: %s does not say `approved: true`; nothing was recorded" % a.file, file=sys.stderr)
                return 1
        else:
            if not a.expect_sha:
                raise ProposalError("--expect-sha SHA256 is required (or, to approve: --from-vault)")
            r = decide_proposal(a.file, a.cmd, a.expect_sha, a.by, a.reason, getattr(a, "patch", None))
        print("%-9s %s (sealed sha256 %s)" % (r["state"], r["id"], r["sealed_sha256"]))
        return 0
    except ProposalError as e:
        print("pai agents: %s" % e, file=sys.stderr)
        return 1


def render_inbox(doc):
    lines = ["AGENTS proposals of %s: %s" % (doc.get("round"), ", ".join("%s %d" % kv for kv in doc["counts"].items()))]
    for p in doc["proposals"]:
        j = p.get("jev") or {}
        lines.append("%-9s %-14s %-8s %s  lanes %s%s" % (p["status"], p["id"], p["lane"], p["sealed_sha256"][:16],
                                                         ", ".join(p.get("affects_lanes") or []) or "-",
                                                         "  jev conflict %.2f (%s)" % (j["conflict"], j.get("lang"))
                                                         if j.get("state") == "ok" else ""))
        if p["status"] == "sealed":
            lines.append("          %s" % p["approve"])
    for u in doc["unsealed"]:
        lines.append("unsealed  %s (%s)" % (u["file"], u["why"]))
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
