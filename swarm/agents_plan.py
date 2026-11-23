"""pai agents plan: detect the instruction-file entry and check / render a `pai-agents-split/1` plan (R7 day-0 stub, R7P-DES-009).

    python -B agents_split.py detect REPO [--json]          entry files: form, lines, who reads what
    python -B agents_split.py check PLAN.json SOURCE        coverage, sha256, destinations, budget, lint
    python -B agents_split.py render PLAN.json SOURCE OUT   write the destination files + line map (verbatim segments)
    python -B agents_split.py view PLAN.json                the Markdown view for Obsidian (generated, never state)

Standard library only. Reads files; `render` writes only under OUT. Nothing here edits a repository.
"""
import hashlib
import json
import os
import re
import subprocess
import sys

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
            t = seg_text(src, a, b)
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


# -- render -----------------------------------------------------------------------------------
def render(plan, source_text):
    """({file: text}, line_map): destination files from verbatim/edited segments in dest order."""
    src = lines_of(source_text)
    files, lmap = {}, []
    order = sorted([g for g in plan["segments"] if g.get("layer") != "delete"],
                   key=lambda g: (g["dest"]["file"], g["dest"].get("order", 0), g["lines"][0]))
    for g in order:
        f = g["dest"]["file"]
        body = files.setdefault(f, [])
        if g.get("transform") == "link-only":
            new = []
        elif g.get("transform") in ("edited", "summarized"):
            new = lines_of(g["new_text"])
        else:
            new = src[g["lines"][0] - 1:g["lines"][1]]
        start = len(body) + 1
        body.extend(new)
        lmap.append({"segment": g["id"], "src": g["lines"], "dest": f,
                     "dest_lines": [start, len(body)] if new else None, "transform": g.get("transform", "verbatim")})
    headed = set()
    for d in plan.get("dests") or []:
        if d.get("referenced_from") and d["file"] in files:
            cf, _, head = d["referenced_from"].partition(":")
            if head and (cf, head) not in headed:
                headed.add((cf, head))
                files.setdefault(cf, []).extend([head, ""])
            files.setdefault(cf, []).append("- %s: read `%s` before changing %s." % (
                d.get("title", d["file"]), d["file"], ", ".join("`%s`" % p for p in d.get("paths") or []) or "that area"))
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


def main(argv=None):
    a = argv if argv is not None else sys.argv[1:]
    if not a:
        print(__doc__)
        return 2
    if a[0] == "detect":
        print(json.dumps(detect(a[1]), indent=1, ensure_ascii=False))
        return 0
    with open(a[1], encoding="utf-8") as f:
        plan = json.load(f)
    if a[0] == "view":
        sys.stdout.write(view(plan))
        return 0
    with open(a[2], encoding="utf-8") as f:
        src = f.read()
    if a[0] == "check":
        probs = check(plan, src)
        for lv, m in probs:
            print("%-5s %s" % (lv, m))
        print("%d error(s), %d warning(s)" % (sum(1 for p in probs if p[0] == "ERROR"), sum(1 for p in probs if p[0] == "WARN")))
        return 1 if any(p[0] == "ERROR" for p in probs) else 0
    if a[0] == "render":
        files, lmap = render(plan, src)
        for f, t in files.items():
            # an L2 destination (`@L2:<lane>`) is input for round.toml, not a repository file
            p = os.path.join(a[3], "l2", f[4:] + ".md") if f.startswith("@L2:") else os.path.join(a[3], f)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(t)
        with open(os.path.join(a[3], "LINE-MAP.json"), "w", encoding="utf-8") as fh:
            json.dump(lmap, fh, indent=1)
        print("wrote %d file(s) and LINE-MAP.json under %s" % (len(files), a[3]))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())


def skeleton_plan(repo, source="AGENTS.md", now="1970-01-01T00:00:00Z"):
    """The usable empty plan: the whole file as one constitution segment. It passes `check`; R7 replaces it
    with a real classification (headings, contracts, lane text, deletions)."""
    path = os.path.join(repo, source)
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    src = lines_of(text)
    return {"format": FORMAT, "version": VERSION, "generated_by": "pai stub", "created": now,
            "source": {"path": source, "sha256": sha(text.replace("\r\n", "\n")), "lines": len(src),
                       "bytes": len(text.encode("utf-8"))},
            "entry": detect(repo), "budget": {"constitution_max_lines": 250, "codex_max_bytes": CODEX_MAX},
            "segments": [{"id": "S001", "lines": [1, len(src)], "layer": "constitution", "kind": "rule",
                          "dest": {"file": source, "order": 1}, "transform": "verbatim",
                          "sha256": sha(seg_text(src, 1, len(src))), "reason": "not classified yet (stub)"}],
            "dests": [{"file": source, "layer": "constitution", "title": "Constitution", "new": False}],
            "decisions": [], "outputs": {"patch": None, "line_map": None}}
