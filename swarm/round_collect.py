"""pai round collect / budget / route.

collect --accept [--lane L] [--only Dn] [--require-receipts]
  The one-page acceptance checks of each lane's newest checkpoint (swarm/round_accept.py); reads only.

collect [--jev] [--write]
  For each lane's newest checkpoint folder (<handoff_dir>/cp-*):
    sums       the checkpoint's SEAL.json (what pai handoff seal writes: HANDOFF.md, NEXT-PR.md, evidence sha256),
               else an older SHA256SUMS line by line: ok | MISMATCH (names the file) | missing
    items      HANDOFF.md's `| ID | state |` rows and Totals line against the lane's queue
               (pai queue check rules): ok | DIFFERS | no queue
    evidence   how many Evidence rows carry a 64-hex sha256, and whether a Totals line is there
    jev        (--jev) JEV reads the handoff and answers two questions: does it CLAIM the work is
               done and checked, and does it SHOW evidence (commands with results, paths with
               sha256)? The deterministic checks above stay the ground truth; JEV only flags a
               handoff as DISAGREES when what it says and what it shows do not match:
                 claims >= 0.7 and (evidence < 0.5, or the sums are not ok)  -> DISAGREES
                 otherwise                                                  -> agrees
               Each request's usage is appended to $PAI_ROUND_JEV_USAGE (default
               <work_root>/jev-usage.jsonl). The key is read only from TYPESAFE_API_KEY (or the
               credential store); it is never printed or written.
  --write saves COLLECT.json and refreshes the board.

budget [--remaining USD] [--per-item USD] [--add LANE USD --note TEXT] [--no-write]
  Also per lane (R7-RUL-038): the tokens (input, output, cache write, cache read) of the lane's Claude sessions, summed from
  Claude's own conversation JSONL (swarm/round_budget.py); a Remote Control session has no cost_usd, so its USD is UNKNOWN,
  never guessed. The tokens go into the lane's `usage` in ROUND.json unless --no-write.
  Per lane: claude -p costs (`cost_usd` / `total_cost_usd` lines in <work_dir>/usage.jsonl),
  manual RC session usage (the same file, source rc-manual, added with --add), JEV requests and
  tokens (<work_dir>/jev-usage.jsonl and the round's), items done (queue). With --remaining it
  suggests how many items the next batch can take: remaining / cost per item (measured, else
  --per-item, else 0.5 USD).
  `[budget] pause_at_usd = N` in round.toml (off when unset): once the total has reached N, after a headless run is
  recorded and on every `budget` that writes, the round is paused as `pai round pause --write` does it, with
  pause.reason "budget"; one line fires once (ROUND.json `budget_pause`), a higher line fires again; headless runs of
  unknown cost are counted and said, not priced (pause_if_over).

route KIND [--text TEXT --jev]
  The model and effort for a kind of work, from [routing] in round.toml (defaults follow the
  mastermind's routing table). --jev adds JEV's tier for TEXT as a suggestion only; its usage goes to
  the one ledger (kind route) and, when set, to $PAI_ROUND_JEV_USAGE.
"""
import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.request

import round as rnd
import round_board
import round_status as rs

CLAIM_EVIDENCE_QUESTIONS = {
    "claims": {
        "type": "noul",
        "instructions": "The handoff says its items are done and that tests or checks were run and passed.",
    },
    "evidence": {
        "type": "noul",
        "instructions": "The handoff shows concrete evidence for its claims: the exact commands that were run together "
                        "with their results or exit codes, or file paths together with sha256 digests. A statement such "
                        "as 'all tests pass' without the command and its output is NOT evidence.",
    },
}
ROUTING_DEFAULTS = {
    "deterministic": {"who": "script or pai command", "model": None, "effort": None},
    "judgement": {"who": "JEV", "model": "jev-latest", "effort": None},
    "research": {"who": "subagent", "model": "haiku", "effort": "low"},
    "feature": {"who": "worker", "model": "sonnet", "effort": "medium"},
    "design": {"who": "mastermind or worker", "model": "opus", "effort": "high"},
    "standalone": {"who": "its own session", "model": "sonnet", "effort": "medium"},
}
SHA64 = re.compile(r"\b[0-9a-f]{64}\b")


# -- JEV with usage --------------------------------------------------------------------------
def usage_path(r):
    return os.environ.get("PAI_ROUND_JEV_USAGE") or os.path.join(r["work_root"], "jev-usage.jsonl")


def jev_ask(state, questions, usage_file, what, timeout=None, kind="collect"):
    """(answers, usage dict). One request, never retried; the usage line is appended either way: to the one ledger
    as KIND, and to USAGE_FILE when there is one."""
    import jev
    key = jev.api_key()[0]
    if not key:
        raise rnd.RoundError("no JEV key: set TYPESAFE_API_KEY (or `set -a; . ~/.config/pai/jev.env; set +a` first)")
    base = os.environ.get("TYPESAFE_BASE_URL", "https://api.typesafe.ai").rstrip("/")
    body = {"model": os.environ.get("JEV_MODEL", "jev-latest"), "state": jev._redact(state), "questions": questions}
    req = urllib.request.Request(base + "/v1/systemone", data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    t0 = time.time()
    rec = {"at": rnd.now(), "what": what, "endpoint": "mock" if not base.startswith("https://api.typesafe.ai") else "typesafe"}
    try:
        with urllib.request.urlopen(req, timeout=timeout or float(os.environ.get("JEV_TIMEOUT") or 30)) as resp:
            data = json.load(resp)
        rec["http"] = 200
    except urllib.error.HTTPError as e:
        rec.update(http=e.code, error="HTTP %s" % e.code)
        data = None
    except (urllib.error.URLError, socket.timeout, TimeoutError, ValueError) as e:
        rec.update(error=type(e).__name__)
        data = None
    rec["seconds"] = round(time.time() - t0, 3)
    usage = data.get("usage") if isinstance(data, dict) and isinstance(data.get("usage"), dict) else {}
    rec.update({k: v for k, v in usage.items() if isinstance(v, (int, float))})
    # F28: also the one ledger (PAI_JEV_USAGE_LOG, else $PAI_SWARM_HOME/jev-usage.jsonl) that `pai jev usage` reads.
    # This file's own lines stay: the per-lane and round totals read them.
    jev.record_usage(kind, usage, rec["seconds"], rec.get("http"), "ok" if data is not None else
                     ("timeout" if rec.get("error") in ("timeout", "TimeoutError") else "error"))
    if usage_file:
        os.makedirs(os.path.dirname(usage_file) or ".", exist_ok=True)
        with open(usage_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
    if data is None:
        raise rnd.RoundError("JEV request failed: %s" % rec.get("error"))
    return data.get("answers") or {}, usage


def noul(ans, k):
    v = (ans.get(k) or {}).get("noul")
    return float(v) if isinstance(v, (int, float)) else None


# -- collect ---------------------------------------------------------------------------------
def _core_handoff():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root not in sys.path:
        sys.path.insert(0, root)
    from pai import handoff
    return handoff


def handoff_sha_state(folder, seal):
    """SEAL.json's handoff_sha256 (the sealed file's sha256) against HANDOFF.md: ok | MISMATCH | unverifiable.
    Approval rewrites the front matter only (status, approved, approval), so those keys are put back before
    the comparison. When the owner's decision is on file (DECISION.json for this body) and the file still
    differs (for example Obsidian rewrote the properties), the value cannot be re-checked: unverifiable."""
    want = seal.get("handoff_sha256")
    path = os.path.join(folder, "HANDOFF.md")
    if not want or not os.path.isfile(path):
        return "MISMATCH"
    if rnd.sha256_file(path) == want:
        return "ok"
    core = _core_handoff()
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        text = f.read()
    try:
        back = core.with_front_matter(text, {"status": "sealed", "approved": "false", "approval": "pending"})
    except core.HandoffError:
        return "MISMATCH"
    if rnd.sha256_bytes(back.encode("utf-8")) == want:
        return "ok"
    try:
        with open(os.path.join(folder, "DECISION.json"), encoding="utf-8") as f:
            decided = json.load(f).get("body_sha256")
    except (OSError, ValueError, AttributeError):
        decided = None
    return "unverifiable" if decided and decided == seal.get("body_sha256") == core.body_sha(text) else "MISMATCH"


def check_seal(folder):
    """The checkpoint folder against the SEAL.json `pai handoff seal` wrote (F25): HANDOFF.md, NEXT-PR.md and
    every evidence file must still have the recorded sha256 (HANDOFF.md: its sealed body, and the recorded
    handoff_sha256, see handoff_sha_state). -> (ok | MISMATCH | empty | missing, [bad names])."""
    path = os.path.join(folder, "SEAL.json")
    if not os.path.isfile(path):
        return "missing", []
    try:
        with open(path, encoding="utf-8") as f:
            seal = json.load(f)
    except (OSError, ValueError):
        return "MISMATCH", ["SEAL.json (unreadable)"]
    if not isinstance(seal, dict):
        return "MISMATCH", ["SEAL.json (not an object)"]
    expect = {}
    hand_body = None
    if seal.get("body_sha256"):  # approval rewrites the front matter only: the sealed body is what counts (as pai handoff checks it)
        hand_body = seal["body_sha256"]
    elif seal.get("handoff_sha256"):
        expect["HANDOFF.md"] = seal["handoff_sha256"]
    if seal.get("next_pr_sha256"):
        expect["NEXT-PR.md"] = seal["next_pr_sha256"]
    ev = seal.get("evidence")
    if isinstance(ev, dict):
        expect.update({str(k): v for k, v in ev.items()})
    bad = []
    if hand_body:
        hp = os.path.join(folder, "HANDOFF.md")
        if not os.path.isfile(hp):
            bad.append("HANDOFF.md (missing)")
        else:
            with open(hp, encoding="utf-8", errors="replace") as f:
                if _core_handoff().body_sha(f.read()) != hand_body:
                    bad.append("HANDOFF.md")
            if not bad and seal.get("handoff_sha256") and handoff_sha_state(folder, seal) == "MISMATCH":
                bad.append("HANDOFF.md (not the file SEAL.json's handoff_sha256 records)")
    for rel, want in expect.items():
        p = os.path.join(folder, rel)
        if os.path.isabs(rel) or ".." in rel.split("/"):
            bad.append("%s (outside the folder)" % rel)
        elif not os.path.isfile(p):
            bad.append("%s (missing)" % rel)
        elif rnd.sha256_file(p) != want:
            bad.append(rel)
    return ("ok" if not bad and (expect or hand_body) else "MISMATCH" if bad else "empty"), bad


def check_sums(folder):
    """SEAL.json first (what pai handoff seal writes); an older SHA256SUMS list still works (R7-RUL-023)."""
    if os.path.isfile(os.path.join(folder, "SEAL.json")):
        return check_seal(folder)
    path = os.path.join(folder, "SHA256SUMS")
    if not os.path.isfile(path):
        return "missing", []
    bad = []
    with open(path, encoding="utf-8") as f:
        lines = [l.rstrip("\n") for l in f if l.strip()]
    for line in lines:
        m = re.match(r"^([0-9a-f]{64})\s+\*?(.+)$", line)
        if not m:
            bad.append("unreadable line")
            continue
        p = os.path.join(folder, m.group(2))
        if os.path.isabs(m.group(2)) or ".." in m.group(2).split("/"):
            bad.append("%s (outside the folder)" % m.group(2))
        elif not os.path.isfile(p):
            bad.append("%s (missing)" % m.group(2))
        elif rnd.sha256_file(p) != m.group(1):
            bad.append(m.group(2))
    return ("ok" if not bad and lines else "MISMATCH" if bad else "empty"), bad


def check_items(handoff_text, work_dir, queue=None):
    qpath = queue or os.path.join(work_dir or "", "queue")
    if not os.path.isfile(qpath):
        return "no queue", []
    try:
        from pai import workqueue
        doc = workqueue.load(qpath)
        evs, _ = workqueue.events(qpath)
    except Exception as e:  # noqa: BLE001
        return "unreadable queue", [str(e)]
    # Compare with the queue as it was when this handoff was checkpointed (its sha256 in the
    # log); a handoff never checkpointed is compared with the queue as it is now.
    sha = rnd.sha256_bytes(handoff_text.encode("utf-8"))
    cut = next((i for i, e in enumerate(evs) if e.get("event") == "checkpoint" and e.get("sha256") == sha), None)
    upto = evs[:cut + 1] if cut is not None else evs
    if cut is not None and isinstance(evs[cut].get("counts"), dict):
        # items appended later (pai queue add) did not exist at that checkpoint
        n = sum(v for v in evs[cut]["counts"].values() if isinstance(v, int))
        if 0 < n < len(doc["items"]):
            doc = dict(doc, items=doc["items"][:n])
    problems = list(workqueue.check_handoff(doc, workqueue.state(doc, upto), handoff_text) or [])
    label = "ok" if not problems else "DIFFERS"
    if cut is None:
        label += " (vs current queue; handoff not checkpointed)"
    return label, problems[:5]


def drafts(ln):
    """F22: the lane's drafts that no seal records ([] without a work folder or without pai.handoff)."""
    if not os.path.isdir(ln.get("work_dir") or ""):
        return []
    from pai import handoff
    return handoff.unsealed_drafts(ln["work_dir"], ln.get("handoff_dir") or "")


def collect_lane(r, ln, use_jev):
    res = _collect_lane(r, ln, use_jev)
    left = drafts(ln)
    if left:
        res["unsealed_drafts"] = left
        warn = "WARNING %d unsealed draft(s) in the work folder: %s" % (len(left), ", ".join(left[:3]))
        res["note"] = warn if res["note"] in ("ok", "no checkpoint yet") else res["note"] + "; " + warn
    return res


def _collect_lane(r, ln, use_jev):
    cp = rs.latest_checkpoint(ln.get("handoff_dir") or "")
    res = {"lane": ln["name"], "checkpoint": cp["name"] if cp else None}
    if not cp:
        return dict(res, sums="-", items="-", note="no checkpoint yet", jev_verdict="-")
    res["sums"], res["sums_bad"] = check_sums(cp["path"])
    hpath = os.path.join(cp["path"], "HANDOFF.md")
    if not os.path.isfile(hpath):
        return dict(res, items="-", note="no HANDOFF.md", jev_verdict="-")
    with open(hpath, encoding="utf-8", errors="replace") as f:
        text = f.read()
    res["handoff_sha256"] = rnd.sha256_bytes(text.encode("utf-8"))
    res["items"], res["items_problems"] = check_items(text, ln.get("work_dir"), ln.get("queue"))
    res["totals_line"] = bool(re.search(r"^\s*(\*\*)?totals?(\*\*)?\s*:", text, re.I | re.M))
    res["evidence_sha_rows"] = len(SHA64.findall(text))
    notes = []
    if res["sums"] != "ok":
        notes.append("seal check %s%s" % (res["sums"], ": " + ", ".join(res["sums_bad"][:3]) if res["sums_bad"] else ""))
    if res["items"].startswith("DIFFERS"):
        notes.append("Items vs queue: " + "; ".join(str(p) for p in res["items_problems"][:2]))
    if not res["totals_line"]:
        notes.append("no Totals line")
    res["jev_verdict"] = "-"
    if use_jev:
        try:
            ans, usage = jev_ask("LANE HANDOFF (%s %s):\n%s" % (r["round"], ln["name"], text[-6000:]),
                                 CLAIM_EVIDENCE_QUESTIONS, usage_path(r), "collect %s %s" % (ln["name"], cp["name"]))
            c, e = noul(ans, "claims"), noul(ans, "evidence")
            res.update(jev_claims=c, jev_evidence=e)
            if c is None or e is None:
                res["jev_verdict"] = "malformed"
            elif c >= 0.7 and (e < 0.5 or res["sums"] != "ok"):
                res["jev_verdict"] = "DISAGREES"
                notes.append("JEV: claims %.2f but evidence %.2f%s" % (c, e, ", sums " + res["sums"] if res["sums"] != "ok" else ""))
            else:
                res["jev_verdict"] = "agrees (claims %.2f, evidence %.2f)" % (c, e)
        except rnd.RoundError as ex:
            res["jev_verdict"] = "error"
            notes.append(str(ex))
    res["note"] = "; ".join(notes) or "ok"
    return res


def collect_main(a, r, out):
    if getattr(a, "accept", False):
        if a.write or a.jev or getattr(a, "write_vault", False):
            raise rnd.RoundError("--accept only reads: leave out --write, --write-vault and --jev")
        import round_accept
        return round_accept.accept_main(a, r, out)
    if getattr(a, "lane", None) or getattr(a, "only", None) or getattr(a, "require_receipts", False):
        raise rnd.RoundError("--lane, --only and --require-receipts go with --accept")
    results = [collect_lane(r, ln, a.jev) for ln in r["lanes"]]
    if a.json:
        print(json.dumps({"format": "pai-round-collect", "version": 1, "round": r["round"], "at": rnd.now(),
                          "lanes": results}, indent=1, ensure_ascii=False), file=out)
    else:
        print("pai round collect %s%s" % (r["round"], "" if a.write else "  (add --write to save COLLECT.json and the board)"), file=out)
        for x in results:
            print("  %-10s %-8s sums %-9s items %-9s jev %-12s %s" % (x["lane"], x["checkpoint"] or "-", x["sums"],
                                                                       x.get("items", "-"), str(x["jev_verdict"]).split(" (")[0],
                                                                       x.get("note", "")), file=out)
    refused = getattr(a, "strict", False) and any(x.get("unsealed_drafts") for x in results)
    if refused:
        print("REFUSED: --strict: unsealed drafts (above)%s" % (
            "; nothing was written" if a.write or getattr(a, "write_vault", False) else ""),
            file=sys.stderr)
        return 1
    if a.write:
        rnd.write_atomic(os.path.join(r["state_dir"], "COLLECT.json"),
                         json.dumps({"format": "pai-round-collect", "version": 1, "round": r["round"], "at": rnd.now(),
                                     "lanes": results}, indent=1, ensure_ascii=False) + "\n")
        r["_collect"] = {x["lane"]: x for x in results}
        round_board.write_board(r, rs.status(r), lambda s: print(s, file=out))
    if getattr(a, "write_vault", False):
        import round_vault
        round_vault.write_vault(r, rs.status(r), {"lanes": results}, lambda s: print(s, file=out), touch_after=300)  # R7-RUL-036: collect refreshes the stamps
    return 1 if any(x["sums"] == "MISMATCH" or x["jev_verdict"] == "DISAGREES" for x in results) else 0


# -- budget ----------------------------------------------------------------------------------
def read_jsonl(path):
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if isinstance(d, dict):
                    yield d
    except OSError:
        return


def lane_usage(r, ln, jev_usd_per_mtok):
    u = {"lane": ln["name"], "claude_p_usd": 0.0, "rc_usd": 0.0, "jev_requests": 0, "jev_tokens": 0}
    for d in read_jsonl(os.path.join(ln["work_dir"], "usage.jsonl")):
        cost = d.get("total_cost_usd", d.get("cost_usd"))
        if isinstance(cost, (int, float)):
            u["rc_usd" if d.get("source") == "rc-manual" else "claude_p_usd"] += float(cost)
    for d in read_jsonl(os.path.join(ln["work_dir"], "jev-usage.jsonl")):
        u["jev_requests"] += 1
        u["jev_tokens"] += int(d.get("input_tokens") or 0) + int(d.get("output_tokens") or 0)
    u["jev_usd"] = u["jev_tokens"] * jev_usd_per_mtok / 1e6
    u["usd"] = round(u["claude_p_usd"] + u["rc_usd"] + u["jev_usd"], 4)
    q = rs.queue_totals(ln["work_dir"], ln.get("queue")) or {}
    u["done"] = int(q.get("done") or 0) + int(q.get("prototype") or 0)
    u["todo"] = int(q.get("todo") or 0) + int(q.get("doing") or 0)
    return u


PAUSE_LINE_MIN, PAUSE_LINE_MAX = 0.01, 1000000.0  # pai/config.py: float:0.01:1000000


def pause_line(cfg):
    """(threshold, problem) of `[budget] pause_at_usd`: None, None when it is not set (off, the default)."""
    v = (cfg.get("budget") or {}).get("pause_at_usd")
    if v is None:
        return None, None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not PAUSE_LINE_MIN <= v <= PAUSE_LINE_MAX:  # the range `pai doctor` checks
        return None, "[budget] pause_at_usd %r ignored: a number from %g to %g (USD), or leave it out" % (
            v, PAUSE_LINE_MIN, PAUSE_LINE_MAX)
    return float(v), None


def round_total(r, cfg):
    """(USD of the round as `pai round budget` counts it, headless runs whose cost is unknown): the same sum as
    budget_main's total."""
    price = float((cfg.get("budget") or {}).get("jev_usd_per_mtok", 0.042))
    total = round(sum(lane_usage(r, ln, price)["usd"] for ln in r["lanes"]), 4) if r["lanes"] else 0.0
    unknown = sum(int((ln.get("headless") or {}).get("unknown_cost_runs") or 0) for ln in r["lanes"])
    return total, unknown


def pause_if_over(r, cfg, log, total=None):
    """The budget line (Z1): when the round's total has reached `[budget] pause_at_usd`, pause the round the way
    `pai round pause --write` does (same lock, same stop request) with `pause.reason` "budget". One threshold fires
    once: ROUND.json keeps `budget_pause.threshold_usd`, and only a higher line fires again. Nothing fires while the
    round is paused or not open. A run of unknown cost adds nothing to the total. -> "paused", "failed" (a pause was
    due and was not recorded) or None. A round without a file has nothing to pause."""
    line, problem = pause_line(cfg)
    if problem:
        log("  budget   %s" % problem)
    if line is None or not r.get("_path"):
        return None
    import round_pause
    cur = rnd.load_round(r["_path"])
    if cur.get("status", "open") != "open" or round_pause.record(cur):
        return None
    fired = (cur.get("budget_pause") or {}).get("threshold_usd")
    if isinstance(fired, (int, float)) and fired >= line:
        return None
    total, unknown = round_total(cur, cfg)
    if total < line:
        return None
    log("  budget   %.4f USD reached the %g USD line ([budget] pause_at_usd)%s: pausing the round" % (
        total, line, "; %d run(s) of unknown cost are not in it" % unknown if unknown else ""))
    try:
        code = round_pause.pause(r, write=True, log=log, trigger={
            "reason": "budget", "total_usd": total, "threshold_usd": line, "unknown_cost_runs": unknown})
    except rnd.RoundError as e:
        log("  budget   NOT PAUSED: %s" % e)
        return "failed"
    r.update(rnd.load_round(r["_path"]))
    return "paused" if round_pause.record(r) else "failed"


def budget_main(a, r, out, cfg=None):
    cfg = cfg if cfg is not None else rnd.load_config(None)[0]
    price = float((cfg.get("budget") or {}).get("jev_usd_per_mtok", 0.042))
    if getattr(a, "add", None):
        name, usd = a.add
        ln = rnd.lane(r, name)
        rec = {"at": rnd.now(), "source": "rc-manual", "cost_usd": float(usd), "note": a.note or ""}
        os.makedirs(ln["work_dir"], exist_ok=True)
        with open(os.path.join(ln["work_dir"], "usage.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print("recorded %.4f USD for %s (rc-manual)" % (float(usd), name), file=out)
    rows = [lane_usage(r, ln, price) for ln in r["lanes"]]
    import round_budget  # R7-RUL-038: tokens from Claude's own conversation files; money stays UNKNOWN without a cost_usd
    for ln, x in zip(r["lanes"], rows):
        tk = round_budget.lane_tokens(ln["worktree"]) if ln.get("worktree") else round_budget.lane_tokens("/nonexistent")
        x["tokens"] = {k: tk[k] for k in ("input", "output", "cache_creation", "cache_read", "messages", "sessions")}
        x["tokens_found"] = tk["found"]
        x["usd_status"] = "UNKNOWN" if not (x["claude_p_usd"] or x["rc_usd"]) else "partial"
        if not getattr(a, "no_write", False) and r.get("_path") and tk["found"]:
            round_budget.save(r, ln["name"], round_budget.usage_record(tk, x["claude_p_usd"] + x["rc_usd"], rnd.now()))
    round_jev = list(read_jsonl(usage_path(r)))
    total = sum(x["usd"] for x in rows)
    done = sum(x["done"] for x in rows)
    per_item = (total / done) if done and total > 0 else (a.per_item or 0.5)
    measured = bool(done and total > 0)
    todo = sum(x["todo"] for x in rows)
    suggest = None
    if a.remaining is not None:
        suggest = max(0, min(todo if todo else 10 ** 6, int(a.remaining // per_item))) if per_item > 0 else todo
    data = {"round": r["round"], "lanes": rows, "round_jev_requests": len(round_jev),
            "round_jev_tokens": sum(int(d.get("input_tokens") or 0) + int(d.get("output_tokens") or 0) for d in round_jev),
            "total_usd": round(total, 4), "items_done": done, "items_left": todo, "usd_per_item": round(per_item, 4),
            "per_item_source": "measured" if measured else ("--per-item" if a.per_item else "default 0.5"),
            "remaining_usd": a.remaining, "suggested_items": suggest}
    unknown = sum(int((ln.get("headless") or {}).get("unknown_cost_runs") or 0) for ln in r["lanes"])
    data["unknown_cost_runs"] = unknown
    quota = round_budget.quota_latest(r)
    if quota:
        data["quota"] = round_budget.quota_json(quota)
    import round_wait as hs  # PAIR21 hlreport: a headless lane has no queue items; say what it has instead
    hl = hs.hl_summary(r)
    data["headless"] = {name: {"state": st["state"], "unknown_cost_runs": int(((rnd.lane(r, name).get("headless")) or {}).get("unknown_cost_runs") or 0)}
                        for name, st in hl["lanes"].items()}
    no_items = bool(hl["lanes"]) and not done and not todo  # only headless lanes have run: nothing to divide the cost by
    if a.json:
        print(json.dumps(data, indent=1), file=out)
        if not getattr(a, "no_write", False) and pause_if_over(r, cfg, lambda s: print(s, file=sys.stderr)) == "failed":
            return 1  # a pause was due and not recorded: a script must see that the brake did not take hold
        return 0
    print("pai round budget %s" % r["round"], file=out)
    for x in rows:
        st = hl["lanes"].get(x["lane"])
        print("  %-10s claude -p %.4f  RC %.4f  JEV %d req / %d tok (%.5f)  = %.4f USD  done %d  left %d" % (
            x["lane"], x["claude_p_usd"], x["rc_usd"], x["jev_requests"], x["jev_tokens"], x["jev_usd"], x["usd"],
            x["done"], x["todo"]), file=out)
        if st:  # the lane's own words: its runs and what is not in the sum
            h = rnd.lane(r, x["lane"]).get("headless") or {}
            print("             headless %s: %d run(s)%s%s%s" % (
                hs.HL_WORDS[st["state"]], int(h.get("runs") or 0),
                ", %d of unknown cost (not in the sum)" % h["unknown_cost_runs"] if h.get("unknown_cost_runs") else "",
                "; the run going now is not in the sum yet" if st["state"] == "running" else "",
                "; the sum is claude -p's own reported cost (usage.jsonl)"), file=out)
            continue
        t = x["tokens"]
        print("             Claude tokens: in %d, out %d, cache write %d, cache read %d (%d message(s), %d session(s)); USD %s" % (
            t["input"], t["output"], t["cache_creation"], t["cache_read"], t["messages"], t["sessions"],
            x["usd_status"] if x["tokens_found"] else "UNKNOWN (no conversation folder found)"), file=out)
    print("  round JEV (collect/route): %d request(s), %d token(s)" % (data["round_jev_requests"], data["round_jev_tokens"]), file=out)
    if quota:
        print(round_budget.quota_line(quota), file=out)
    if no_items:
        print("  total %.4f USD; headless lanes have no queue items, so there is no per-item figure" % total, file=out)
    else:
        print("  total %.4f USD for %d item(s): %.4f USD per item (%s)" % (total, done, per_item, data["per_item_source"]), file=out)
    if unknown:
        print("  %d headless run(s) of unknown cost (no result from claude): not in the total" % unknown, file=out)
    if suggest is not None and no_items:
        print("  remaining %.2f USD: no item count for headless lanes; each run is capped by --max-budget-usd" % a.remaining, file=out)
    elif suggest is not None:
        print("  remaining %.2f USD -> next batch: about %d item(s) of the %d left" % (a.remaining, suggest, todo), file=out)
    if not getattr(a, "no_write", False) and pause_if_over(r, cfg, lambda s: print(s, file=out)) == "failed":
        return 1
    return 0


# -- routing ---------------------------------------------------------------------------------
def routing(cfg):
    r = dict((k, dict(v)) for k, v in ROUTING_DEFAULTS.items())
    for k, v in ((cfg.get("routing") or {}).get("kinds") or {}).items():
        if not isinstance(v, dict):
            raise rnd.RoundError("[routing.kinds] %s must be a table (model, effort, who)" % k)
        r[k] = dict(r.get(k) or {}, **v)
    return r


def route_main(a, cfg, out):
    table = routing(cfg)
    if a.kind not in table:
        raise rnd.RoundError("unknown kind %r; known: %s (add more under [routing.kinds])" % (a.kind, ", ".join(sorted(table))))
    x = table[a.kind]
    print("%s: %s%s%s" % (a.kind, x.get("who") or "worker", ", model %s" % x["model"] if x.get("model") else "",
                          ", effort %s" % x["effort"] if x.get("effort") else ""), file=out)
    if a.jev:
        if not a.text:
            raise rnd.RoundError("--jev needs --text (the item to judge)")
        import jev
        ans, _ = jev_ask("TITLE: %s\n\n%s" % (a.text[:120], a.text), {"tier": jev.TRIAGE_QUESTIONS["tier"]},
                         os.environ.get("PAI_ROUND_JEV_USAGE"), "route %s" % a.kind, kind="route")  # no round, so no round file
        t = ans.get("tier") or {}
        print("  JEV suggests %s (confidence %s); the table above stays the rule" % (t.get("choice"), t.get("confidence")), file=out)
    return 0
