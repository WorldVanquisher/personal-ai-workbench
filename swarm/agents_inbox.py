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
            cur = {"old": old, "new": new, "path": new or old, "hunks": [], "removed": [], "added": []}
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
      contract's dests[].paths in the split plan;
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
            cpaths = (dests.get(c) or {}).get("paths") or []
            for ln in lanes:
                d = ln.get("def") or {}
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
    "clear": "A careful developer given the PROPOSED RULE CHANGE above would know what action the changed rule "
             "requires or forbids. Answer yes unless the change is vague, contradictory, or uses undefined terms.",
    "conflict": "The PROPOSED RULE CHANGE above contradicts at least one of the EXISTING RULES above: it requires "
                "something an existing rule forbids, or forbids something an existing rule requires, and the change "
                "does not remove that existing rule. Answer yes only for a direct contradiction.",
}


def lang_of(text):
    """zh when at least a fifth of the letters are CJK, else en (scores are compared within one language)."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return "en"
    return "zh" if sum(1 for c in letters if CJK_RE.match(c)) * 5 >= len(letters) else "en"


def jev_state_text(existing, files):
    added = "\n".join("+ " + a for f in files for a in f["added"])
    removed = sum(len(f["removed"]) for f in files)
    return ("EXISTING RULES (the rule files before the change):\n%s\n\nPROPOSED RULE CHANGE (%d line(s) removed; "
            "added lines below):\n%s" % (existing[:12000] or "(none)", removed, added[:6000] or "(only removals)"))


def jev_scores(existing, files, ask=None):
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
        ans = ask(jev_state_text(existing, files), qs)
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
    app = applies(repo, base, head, p["patch"], files)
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
        jev = jev_scores(existing, files, jev_ask)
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


def seal_lane(lane_dir, repo=None, checkpoint=None, use_jev=False, now=None):
    """Seal every proposal of one lane that is not sealed yet (`pai handoff seal` calls this once per
    checkpoint, R7-INB-007). Returns [{file, id, state, sealed_sha256 | problem}]; one bad proposal
    does not stop the others or the checkpoint."""
    out = []
    for md in sorted(_glob_proposals(os.path.join(lane_dir, "proposals"))):
        try:
            r = seal_proposal(md, repo, use_jev, now, checkpoint=checkpoint)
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


def inbox(round_dir):
    files = find_proposals(round_dir)
    return {"format": INBOX_FORMAT, "version": 1, "round": os.path.basename(round_dir.rstrip("/")),
            "proposals": [], "unsealed": [{"file": os.path.relpath(f, round_dir), "why": "stub: not sealed"} for f in files],
            "counts": {"sealed": 0, "approved": 0, "rejected": 0, "modified": 0, "merged": 0}}


def decision_entries(inbox_doc):
    return []


def prplan(round_dir, repo, base=None):
    return {"format": "pai-agents-pr-plan", "version": 1, "commits": [], "refused": [], "conflicts": []}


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
    ib.add_argument("round_dir", help="<vault>/Agent Inbox/<ROUND>")
    ib.add_argument("--json", action="store_true")
    return ap


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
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
            print(json.dumps(doc, indent=1, ensure_ascii=False) if a.json else render_inbox(doc))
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
        lines.append("%-9s %-14s %-8s %s  lanes %s" % (p["status"], p["id"], p["lane"], p["sealed_sha256"][:16],
                                                       ", ".join(p.get("affects_lanes") or []) or "-"))
    for u in doc["unsealed"]:
        lines.append("unsealed  %s (%s)" % (u["file"], u["why"]))
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
