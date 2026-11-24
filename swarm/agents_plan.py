"""pai agents plan: detect the instruction-file entry and check / render a `pai-agents-split/1` plan
(format: docs/AGENTS-PLAN.md, schema: docs/agents-split.schema.json; R7-AGT, from the R7P-DES-009 day-0 prototype).

    python -B agents_plan.py [plan] [REPO] [--out PLAN.json]  a plan split by heading (R7-AGT-001)
    python -B agents_plan.py detect REPO [--json]          entry files: form, lines, who reads what
    python -B agents_plan.py check PLAN.json SOURCE        coverage, sha256, destinations, budget, lint
    python -B agents_plan.py render PLAN.json SOURCE OUT   write the destination files + line map (verbatim segments)
    python -B agents_plan.py view PLAN.json                the Markdown view for Obsidian (generated, never state)

Standard library only. Reads files; `render` writes only under OUT. Nothing here edits a repository.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time

FORMAT, VERSION = "pai-agents-split", 1
LAYERS = ("constitution", "contract", "lane", "delete")
KINDS = ("rule", "heading", "blank", "outdated", "status-report", "duplicate", "conflict", "environment")
TRANSFORMS = ("verbatim", "edited", "summarized", "link-only")
ENTRY_NAMES = ("AGENTS.md", "CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md", "AGENTS.override.md")
LOCAL_PATH_RE = re.compile(r"(?:/home/|/Users/|/root/|/srv/|[A-Za-z]:\\\\Users\\\\|~/)[^\s`'\")\]]*")
ROUND_ID_RE = re.compile(r"\bR\d+-[A-Z]{2,5}-\d{3}\b|\bround \d+\b", re.I)
IMPORT_RE = re.compile(r"^@(\S+)\s*$")
CODEX_MAX = 32 * 1024


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def lines_of(text):
    t = text.replace("\r\n", "\n")
    if t.endswith("\n"):
        t = t[:-1]
    return t.split("\n")


def seg_text(src_lines, a, b):
    return "\n".join(src_lines[a - 1:b])


# -- detect -----------------------------------------------------------------------------------
def git_mode(repo, rel):
    try:
        out = subprocess.run(["git", "-C", repo, "ls-files", "-s", "--", rel], capture_output=True, text=True,
                             timeout=20).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return None
    return out[0] if out else None


def imports(text):
    out, fence = [], False
    for line in lines_of(text):
        if line.strip().startswith("```"):
            fence = not fence
            continue
        m = None if fence else IMPORT_RE.match(line.strip())
        if m:
            out.append(m.group(1))
    return out


def detect(repo):
    files = []
    for rel in ENTRY_NAMES:
        p = os.path.join(repo, rel)
        if not os.path.lexists(p):
            continue
        e = {"path": rel, "git_mode": git_mode(repo, rel)}
        e["tracked"] = e["git_mode"] is not None
        if os.path.islink(p):
            e.update(form="symlink", target=os.readlink(p))
        else:
            with open(p, "rb") as f:
                raw = f.read()
            text = raw.decode("utf-8", errors="replace")
            imp = imports(text)
            body = [l for l in lines_of(text) if l.strip() and not IMPORT_RE.match(l.strip())]
            if e["git_mode"] == "120000":
                e.update(form="symlink-as-text", target=text.strip())  # core.symlinks=false checkout
            else:
                e.update(form="import" if imp and not body else ("file+import" if imp else "file"), imports=imp)
            e.update(lines=len(lines_of(text)) if text else 0, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
                     eol="crlf" if b"\r\n" in raw else "lf", bom=raw.startswith(b"\xef\xbb\xbf"))
        files.append(e)
    return {"files": files, "readers": readers({f["path"]: f for f in files})}


def readers(by):
    """Who reads what at the worktree root, by the documented rules (A2 C7, X1-X3). Not a real run."""
    claude_blockers = [n for n in ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md") if n in by]
    claude = [n for n in ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md") if n in by]
    via = []
    for n in claude:
        if by[n].get("form") in ("symlink",):
            via.append(by[n].get("target"))
        via += by[n].get("imports") or []
    if not claude_blockers and "AGENTS.md" in by:
        claude.append("AGENTS.md")
    bad = [n for n in claude if by[n].get("form") == "symlink-as-text"]
    codex = ["AGENTS.override.md"] if "AGENTS.override.md" in by else (["AGENTS.md"] if "AGENTS.md" in by else [])
    return {"claude-code": {"reads": claude, "via_import_or_link": sorted(set(v for v in via if v)),
                            "broken": bad, "evidence": "docs: code.claude.com/docs/en/memory (not a real run)"},
            "codex": {"reads": codex, "evidence": "docs: learn.chatgpt.com/docs/agent-configuration/agents-md (not a real run)"}}


# -- check ------------------------------------------------------------------------------------
def check(plan, source_text):
    """[(level, message)], level in ERROR | WARN."""
    out = []
    E = lambda m: out.append(("ERROR", m))  # noqa: E731
    W = lambda m: out.append(("WARN", m))  # noqa: E731
    if plan.get("format") != FORMAT or plan.get("version") != VERSION:
        E("not a %s/%d plan" % (FORMAT, VERSION))
        return out
    src = lines_of(source_text)
    s = plan.get("source") or {}
    if s.get("sha256") != sha(source_text.replace("\r\n", "\n")):
        E("source.sha256 does not match the source file: the plan was made for other bytes")
    if s.get("lines") != len(src):
        E("source.lines is %s, the file has %d" % (s.get("lines"), len(src)))
    segs = plan.get("segments") or []
    seen, nxt = set(), 1
    for g in sorted(segs, key=lambda g: g["lines"][0]):
        a, b = g["lines"]
        if g["id"] in seen:
            E("segment id %s repeated" % g["id"])
        seen.add(g["id"])
        if a != nxt:
            E("%s: lines %d-%d; expected to start at %d (%s)" % (g["id"], a, b, nxt, "gap" if a > nxt else "overlap"))
        nxt = b + 1
        if g.get("layer") not in LAYERS:
            E("%s: layer %r not one of %s" % (g["id"], g.get("layer"), ", ".join(LAYERS)))
        if g.get("kind") and g["kind"] not in KINDS:
            E("%s: kind %r not one of %s" % (g["id"], g["kind"], ", ".join(KINDS)))
        if g.get("sha256") and g["sha256"] != sha(seg_text(src, a, b)):
            E("%s: sha256 differs from lines %d-%d of the source" % (g["id"], a, b))
        if g.get("layer") == "delete":
            if not g.get("reason"):
                E("%s: a deleted segment needs a reason" % g["id"])
        elif not (g.get("dest") or {}).get("file"):
            E("%s: layer %s needs dest.file" % (g["id"], g.get("layer")))
        if g.get("transform", "verbatim") not in TRANSFORMS:
            E("%s: transform %r" % (g["id"], g.get("transform")))
        if g.get("transform") in ("edited", "summarized") and not g.get("new_text"):
            E("%s: transform %s needs new_text (the reviewer must see the exact words)" % (g["id"], g["transform"]))
        for c in g.get("conflicts") or []:
            if c.get("kind") not in ("rule-rule", "rule-code", "rule-practice"):
                E("%s: conflict kind %r" % (g["id"], c.get("kind")))
            if not c.get("decision"):
                W("%s: conflict with %s has no decision id: it will be copied as is" % (g["id"], c.get("with")))
        if g.get("layer") == "constitution":
            # lint what lands in the constitution: the reviewed new_text of an edited segment, not the old lines
            t = g.get("new_text") or "" if g.get("transform") in ("edited", "summarized") else \
                ("" if g.get("transform") == "link-only" else seg_text(src, a, b))
            if LOCAL_PATH_RE.search(t):
                E("%s: a local machine path goes into the constitution: %s" % (g["id"], LOCAL_PATH_RE.search(t).group(0)))
            if ROUND_ID_RE.search(t):
                W("%s: a round or item id goes into the constitution (%s): dated text belongs in L2 or nowhere"
                  % (g["id"], ROUND_ID_RE.search(t).group(0)))
    if nxt != len(src) + 1:
        E("segments end at line %d; the source has %d lines" % (nxt - 1, len(src)))
    # destinations
    dests = {d["file"]: d for d in plan.get("dests") or []}
    used = {}
    for g in segs:
        f = (g.get("dest") or {}).get("file")
        if f:
            used.setdefault(f, []).append(g["id"])
            if f not in dests and not f.startswith("@L2"):
                E("%s: dest %s is not listed in dests" % (g["id"], f))
        for c in g.get("copies") or []:     # rev N1: heading copies and N2 inserts also fill a destination
            used.setdefault(c.get("file"), []).append(g["id"])
    for ins in plan.get("inserts") or []:
        used.setdefault(ins.get("file"), []).append(ins.get("id"))
    const = [d for d in dests.values() if d.get("layer") == "constitution"]
    if len(const) != 1:
        E("exactly one constitution destination expected, found %d" % len(const))
    for f, d in dests.items():
        if f not in used:
            W("dest %s receives no segment" % f)
        if d.get("layer") == "contract" and not d.get("referenced_from"):
            E("contract %s is not referenced from the constitution (referenced_from)" % f)
    # budget
    b = plan.get("budget") or {}
    cl = sum(g["lines"][1] - g["lines"][0] + 1 for g in segs if g.get("layer") == "constitution")
    cb = len("\n".join(seg_text(src, *g["lines"]) for g in segs if g.get("layer") == "constitution").encode("utf-8"))
    if cl > (b.get("constitution_max_lines") or 250):
        W("constitution is %d lines (target %d)" % (cl, b.get("constitution_max_lines") or 250))
    if cb > (b.get("codex_max_bytes") or CODEX_MAX):
        W("constitution is %d bytes: over Codex's %d byte limit before any nested file or L2" % (cb, CODEX_MAX))
    return out


# -- schema -----------------------------------------------------------------------------------
SCHEMA_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "agents-split.schema.json")
_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def _is(v, t):
    if t == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "number":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    return isinstance(v, _TYPES[t])


def schema_problems(obj, schema=None, root=None, where="$"):
    """The JSON Schema subset docs/agents-split.schema.json uses (type, const, enum, required, properties,
    additionalProperties, items, prefixItems, min/maxItems, pattern, minimum/maximum, $ref to #/$defs, allOf).
    Returns ["$.path: message", ...]; [] means valid. Standard library only (no jsonschema package)."""
    if schema is None:
        with open(SCHEMA_PATH, encoding="utf-8") as f:
            schema = json.load(f)
    root = root if root is not None else schema
    out = []
    if "$ref" in schema:
        ref = root
        for part in schema["$ref"].lstrip("#/").split("/"):
            ref = ref[part]
        out += schema_problems(obj, ref, root, where)
    for sub in schema.get("allOf") or []:
        out += schema_problems(obj, sub, root, where)
    t = schema.get("type")
    if t is not None and not any(_is(obj, x) for x in (t if isinstance(t, list) else [t])):
        return out + ["%s: expected %s, got %s" % (where, t, type(obj).__name__)]
    if "const" in schema and obj != schema["const"]:
        out.append("%s: must be %r" % (where, schema["const"]))
    if "enum" in schema and obj not in schema["enum"]:
        out.append("%s: %r not one of %s" % (where, obj, schema["enum"]))
    if isinstance(obj, str) and "pattern" in schema and not re.search(schema["pattern"], obj):
        out.append("%s: %r does not match %s" % (where, obj, schema["pattern"]))
    if _is(obj, "number"):
        if "minimum" in schema and obj < schema["minimum"]:
            out.append("%s: below %s" % (where, schema["minimum"]))
        if "maximum" in schema and obj > schema["maximum"]:
            out.append("%s: above %s" % (where, schema["maximum"]))
    if isinstance(obj, dict):
        for k in schema.get("required") or []:
            if k not in obj:
                out.append("%s: missing %s" % (where, k))
        props = schema.get("properties") or {}
        for k, v in obj.items():
            if k in props:
                out += schema_problems(v, props[k], root, "%s.%s" % (where, k))
            elif schema.get("additionalProperties") is False:
                out.append("%s: unknown field %s" % (where, k))
            elif isinstance(schema.get("additionalProperties"), dict):
                out += schema_problems(v, schema["additionalProperties"], root, "%s.%s" % (where, k))
    if isinstance(obj, list):
        if len(obj) < schema.get("minItems", 0) or len(obj) > schema.get("maxItems", len(obj)):
            out.append("%s: %d item(s)" % (where, len(obj)))
        pre = schema.get("prefixItems") or []
        for i, v in enumerate(obj):
            if i < len(pre):
                out += schema_problems(v, pre[i], root, "%s[%d]" % (where, i))
            elif "items" in schema:
                out += schema_problems(v, schema["items"], root, "%s[%d]" % (where, i))
    return out


# -- render -----------------------------------------------------------------------------------
def _link_text(d, form, columns):
    if form in ("table", "table-row"):
        cells = (d.get("link") or {}).get("cells") or {}
        return "| %s |" % " | ".join(cells.get(c, "") for c in columns) if columns else \
            "| [`%s`](%s) | %s |" % (os.path.basename(d["file"]), d["file"], ", ".join("`%s`" % p for p in d.get("paths") or []))
    return "- %s: read `%s` before changing %s." % (
        d.get("title", d["file"]), d["file"], ", ".join("`%s`" % p for p in d.get("paths") or []) or "that area")


def render(plan, source_text):
    """({file: text}, line_map): the destination files of a plan.

    Per destination, its pieces are sorted by `order` (a sort key, default 0; ties keep source order): segments
    (verbatim, edited/summarized -> new_text, link-only -> nothing), heading `copies`, `inserts` (no source line)
    and the contracts `index`. A piece with `after: S###|I###` goes right after that piece instead. Without an
    `index`, each contract's pointer is a bullet appended under its `referenced_from` heading (day-0 behaviour)."""
    src = lines_of(source_text)
    pieces = []          # (file, key, tiebreak, id, after, lines, transform, src_range)
    for g in plan.get("segments") or []:
        if g.get("layer") == "delete":
            continue
        d = g.get("dest") or {}
        if g.get("transform") == "link-only":
            new = []
        elif g.get("transform") in ("edited", "summarized"):
            new = lines_of(g["new_text"])
        else:
            new = src[g["lines"][0] - 1:g["lines"][1]]
        pieces.append((d["file"], d.get("order", 0), g["lines"][0], g["id"], d.get("after"), new,
                       g.get("transform", "verbatim"), g["lines"]))
        for i, c in enumerate(g.get("copies") or []):
            pieces.append((c["file"], c.get("order", 0), g["lines"][0], "%s.c%d" % (g["id"], i + 1), c.get("after"),
                           lines_of(c["new_text"]), "copy", g["lines"]))
    for ins in plan.get("inserts") or []:
        pieces.append((ins["file"], ins.get("order", 0), 0, ins["id"], ins.get("after"), lines_of(ins["text"]),
                       "insert", None))
    idx = plan.get("index")
    contracts = [d for d in plan.get("dests") or [] if d.get("layer") == "contract" and d.get("referenced_from")]
    if idx:
        form = idx.get("form", "bullet")
        cols = idx.get("columns") or []
        body = ([idx["anchor"], ""] if idx.get("anchor") else [])
        if form == "table":
            heads = cols or ["Contract", "Read before changing"]
            body += ["| %s |" % " | ".join(heads), "|%s" % ("---|" * len(heads))]
        body += [_link_text(d, form, cols) for d in sorted(contracts, key=lambda d: (d.get("link") or {}).get("order", 0))]
        if idx.get("catch_all"):
            body.append(idx["catch_all"])
        pieces.append((idx["file"], idx.get("order", 0), 0, "index", idx.get("after"), body,
                       "generated-link", None))
    files, lmap = {}, []
    for f in sorted(set(p[0] for p in pieces)):
        mine = [p for p in pieces if p[0] == f]
        seq = sorted([p for p in mine if not p[4]], key=lambda p: (p[1], p[2]))
        pending = [p for p in mine if p[4]]
        while pending:
            placed = False
            for p in list(pending):
                ids = [q[3] for q in seq]
                if p[4] in ids:
                    seq.insert(ids.index(p[4]) + 1, p)
                    pending.remove(p)
                    placed = True
            if not placed:          # `after` names a piece of another destination: keep it, at the end
                seq += pending
                break
        body = files.setdefault(f, [])
        for p in seq:
            start = len(body) + 1
            body.extend(p[5])
            lmap.append({"segment": p[3] if p[3] != "index" else None, "src": p[7], "dest": f,
                         "dest_lines": [start, len(body)] if p[5] else None, "transform": p[6]})
    if not idx:
        headed = set()
        for d in contracts:
            if d["file"] in files:
                cf, _, head = d["referenced_from"].partition(":")
                if head and (cf, head) not in headed:
                    headed.add((cf, head))
                    files.setdefault(cf, []).extend([head, ""])
                files.setdefault(cf, []).append(_link_text(d, "bullet", []))
                lmap.append({"segment": None, "src": None, "dest": cf, "dest_lines": [len(files[cf])] * 2,
                             "transform": "generated-link", "for": d["file"]})
    return {f: "\n".join(v) + "\n" for f, v in files.items()}, lmap


def view(plan):
    out = ["# AGENTS.md split plan (%s)" % plan["source"]["path"], "",
           "Generated from AGENTS-SPLIT.json by `pai agents plan --view`; edit the JSON, not this page.", "",
           "| Segment | Lines | Layer | Destination | Transform | Reason | Conflicts |", "|---|---|---|---|---|---|---|"]
    for g in plan["segments"]:
        out.append("| %s | %d-%d | %s | %s | %s | %s | %s |" % (
            g["id"], g["lines"][0], g["lines"][1], g["layer"] + ("/" + g["kind"] if g.get("kind") else ""),
            (g.get("dest") or {}).get("file", "-"), g.get("transform", "verbatim"), g.get("reason", ""),
            "; ".join("%s %s (%s)" % (c["kind"], c["with"], c.get("decision") or "no decision") for c in g.get("conflicts") or [])
            or "-"))
    return "\n".join(out) + "\n"




# -- plan: heading-based segmentation (R7-AGT-001) ---------------------------------------------
ATX_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
# A block label at column 0 that ends with a colon ("Review Today (private workbench):"), the way long
# AGENTS.md files often head a feature block without Markdown heading syntax. Not a list item, not a sentence.
LABEL_RE = re.compile(r"^([A-Za-z0-9][^:`|]{1,118}[^\s.:]):$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
BY_HEADING = "按标题，待人改"   # the default reason: chosen by heading level only, a person edits it


def headings(src_lines):
    """[(line, level, text)]: ATX headings (level 1-6) and column-0 block labels (level 7), outside code fences."""
    out, fence = [], None
    for n, line in enumerate(src_lines, 1):
        m = FENCE_RE.match(line)
        if m:
            fence = None if fence == m.group(1) else (fence or m.group(1))
            continue
        if fence:
            continue
        m = ATX_RE.match(line)
        if m:
            out.append((n, len(m.group(1)), m.group(2).strip()))
            continue
        m = LABEL_RE.match(line)
        if m and n > 1 and not src_lines[n - 2].strip():   # a label starts a block: blank line above it
            out.append((n, 7, m.group(1).strip()))
    return out


def slug(text):
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (s[:48].rstrip("-") or "section")


def default_layer(level):
    """The default before any person looks: title and top sections are constitution, deeper ones are contract
    candidates. 1-2 -> constitution; 3-6 and block labels -> contract."""
    return "constitution" if level <= 2 else "contract"


def plan(repo, source="AGENTS.md", now=None, generated_by="pai agents plan"):
    """A `pai-agents-split/1` plan for REPO/SOURCE, split at every heading. Each segment runs from its heading
    to the line before the next heading; lines before the first heading are their own segment. Every layer is
    a default from the heading level, with reason "按标题，待人改"; a top-level segment that holds a local
    machine path defaults to delete/environment instead. The result passes `check` (0 errors)."""
    path = os.path.join(repo, source)
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    src = lines_of(text) if text else []
    now = now or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    hs = headings(src)
    starts = [h[0] for h in hs]
    if not starts or starts[0] != 1:
        starts = [1] + starts
    info = {h[0]: h for h in hs}
    segs, dests = [], [{"file": source, "layer": "constitution", "title": "Constitution", "new": False}]
    contracts = {}
    current = None   # the heading in force (for a preamble: none)
    for i, a in enumerate(starts):
        if not src:
            break
        b = (starts[i + 1] - 1) if i + 1 < len(starts) else len(src)
        h = info.get(a)
        if h:
            current = h
        level = h[1] if h else 1
        layer = default_layer(level)
        body = [l for l in src[a:b] if l.strip()] if h else [l for l in src[a - 1:b] if l.strip()]
        kind = "rule" if body else ("heading" if h else "blank")
        g = {"id": "S%03d" % (len(segs) + 1), "lines": [a, b], "heading": current[2] if current else None,
             "sha256": sha(seg_text(src, a, b)), "layer": layer, "kind": kind, "transform": "verbatim",
             "reason": "%s (%s → %s)" % (BY_HEADING, ("H%d" % level) if level <= 6 else "block label", layer),
             "evidence": "推断 (heading level only)"}
        lp = LOCAL_PATH_RE.search(seg_text(src, a, b)) if layer == "constitution" else None
        if lp:   # a local path may never reach the constitution (check rule 6): default to delete, a person decides
            g.update(layer="delete", kind="environment",
                     reason="%s: holds a local machine path (%s); not constitution text" % (BY_HEADING, lp.group(0)))
        elif layer == "constitution":
            g["dest"] = {"file": source, "order": len(segs) + 1}
        else:
            f = "docs/contracts/%s.md" % slug(current[2])
            g["dest"] = {"file": f, "order": len(segs) + 1}
            if f not in contracts:
                contracts[f] = {"file": f, "layer": "contract", "title": current[2], "paths": [],
                                "referenced_from": "%s:## Contracts" % source, "new": True}
                dests.append(contracts[f])
        segs.append(g)
    if not src:
        segs = []
    return {"format": FORMAT, "version": VERSION, "generated_by": generated_by, "created": now,
            "source": {"path": source, "sha256": sha(text.replace("\r\n", "\n")), "lines": len(src),
                       "bytes": len(text.encode("utf-8"))},
            "entry": detect(repo), "budget": {"constitution_max_lines": 250, "codex_max_bytes": CODEX_MAX},
            "segments": segs, "dests": dests, "decisions": [], "outputs": {"patch": None, "line_map": None}}


def skeleton_plan(repo, source="AGENTS.md", now="1970-01-01T00:00:00Z"):
    """Day-0 name kept for callers (R7P-DES-009): now the heading-based plan (R7-AGT-001)."""
    return plan(repo, source, now=now, generated_by="pai agents plan")


def whole_file_plan(repo, source="AGENTS.md", now="1970-01-01T00:00:00Z"):
    """The day-0 stub: the whole file as one constitution segment (passes `check`)."""
    p = plan(repo, source, now=now)
    n = p["source"]["lines"]
    with open(os.path.join(repo, source), encoding="utf-8", errors="replace") as f:
        src = lines_of(f.read())
    p["segments"] = [{"id": "S001", "lines": [1, n], "layer": "constitution", "kind": "rule",
                      "dest": {"file": source, "order": 1}, "transform": "verbatim",
                      "sha256": sha(seg_text(src, 1, n)), "reason": "not classified yet (stub)"}]
    p["dests"] = p["dests"][:1]
    return p


# -- command line ---------------------------------------------------------------------------------
USAGE = """usage:
  pai agents plan [REPO] [--source AGENTS.md] [--out PLAN.json]     make a plan (prints it without --out)
  pai agents plan --check PLAN.json [SOURCE] [--schema]               coverage, sha256, destinations, budget, lint
  pai agents plan --render PLAN.json SOURCE OUT                       destination drafts + LINE-MAP.json under OUT
  pai agents plan --view PLAN.json                                    the Markdown table for Obsidian
  pai agents plan --detect [REPO]                                     entry files: form, lines, who reads what
  pai agents plan --refs / --routing                                  Block B (R7-AGT-004), not implemented yet
Before integration run it as: python3 -B swarm/agents_plan.py ... (the day-0 verbs detect/check/render/view
without dashes still work)."""


def _load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f) if p.endswith(".json") else f.read()


def main(argv=None):
    a = list(argv if argv is not None else sys.argv[1:])
    if a and a[0] == "plan":            # `pai agents plan ...` passed whole
        a = a[1:]
    if a and a[0] in ("detect", "check", "render", "view"):
        a[0] = "--" + a[0]
    if a and a[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    if a and a[0] in ("--refs", "--routing"):
        print("pai agents plan %s: not implemented yet (Block B, R7-AGT-004)" % a[0], file=sys.stderr)
        return 2
    if a and a[0] == "--detect":
        print(json.dumps(detect(a[1] if len(a) > 1 else "."), indent=1, ensure_ascii=False))
        return 0
    if a and a[0] == "--view":
        sys.stdout.write(view(_load(a[1])))
        return 0
    if a and a[0] == "--check":
        if len(a) < 2:
            print(USAGE, file=sys.stderr)
            return 2
        pl = _load(a[1])
        rest = [x for x in a[2:] if not x.startswith("--")]
        src = _load(rest[0]) if rest else _load(pl["source"]["path"])
        probs = check(pl, src)
        if "--schema" in a:
            try:
                probs = [("ERROR", "schema: " + m) for m in schema_problems(pl)] + probs
            except OSError:
                probs = [("WARN", "schema: %s not found, not validated" % SCHEMA_PATH)] + probs
        for lv, m in probs:
            print("%-5s %s" % (lv, m))
        print("%d error(s), %d warning(s)" % (sum(1 for p in probs if p[0] == "ERROR"), sum(1 for p in probs if p[0] == "WARN")))
        return 1 if any(p[0] == "ERROR" for p in probs) else 0
    if a and a[0] == "--render":
        if len(a) < 4:
            print(USAGE, file=sys.stderr)
            return 2
        pl, src, out = _load(a[1]), _load(a[2]), a[3]
        files, lmap = render(pl, src)
        for f, t in files.items():
            # an L2 destination (`@L2:<lane>`) is input for the lane definition, not a repository file
            p = os.path.join(out, "l2", f[4:] + ".md") if f.startswith("@L2:") else os.path.join(out, f)
            os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(t)
        with open(os.path.join(out, "LINE-MAP.json"), "w", encoding="utf-8") as fh:
            json.dump(lmap, fh, indent=1)
        print("wrote %d file(s) and LINE-MAP.json under %s" % (len(files), out))
        return 0
    # make a plan
    repo, source, out = ".", "AGENTS.md", None
    i = 0
    while i < len(a):
        if a[i] == "--source" and i + 1 < len(a):
            source, i = a[i + 1], i + 2
        elif a[i] == "--out" and i + 1 < len(a):
            out, i = a[i + 1], i + 2
        elif a[i].startswith("-"):
            print(USAGE, file=sys.stderr)
            return 2
        else:
            repo, i = a[i], i + 1
    if not os.path.isfile(os.path.join(repo, source)):
        print("pai agents plan: no %s in %s (entry files: see --detect)" % (source, repo), file=sys.stderr)
        return 1
    pl = plan(repo, source)
    text = json.dumps(pl, indent=1, ensure_ascii=False) + "\n"
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(text)
        n = {}
        for g in pl["segments"]:
            n[g["layer"]] = n.get(g["layer"], 0) + 1
        print("wrote %s: %d segment(s) (%s), %d destination(s); every layer is a default by heading level: review it"
              % (out, len(pl["segments"]), ", ".join("%s %d" % kv for kv in sorted(n.items())), len(pl["dests"])))
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
