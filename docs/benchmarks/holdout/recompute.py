#!/usr/bin/env python3
"""Recompute every number of ../acceptance-checker-holdout.md from the derived data in data/. Standard library only.

    python3 -B recompute.py                      one table, "key | value", every number the report uses
    python3 -B recompute.py --check FILE...      the generated tables inside the report(s) match the data
    python3 -B recompute.py --update FILE...     rewrite those tables

A generated table sits between "<!-- recompute:NAME -->" and "<!-- /recompute -->". Files whose name ends in
.zh-CN.md get Chinese headings; the numbers and ids are the same.

data/samples.jsonl   one labelled sample: set, id, kind, clean, class (D1..D9), base, variant, testfile, newtest
data/runs.jsonl      one counting run of one checker version over one set: run, set, version, status, note
data/verdicts.jsonl  one sample in one run: verdict (accept | reject | error) and, per reason the checker gave,
                     [class, source (acc = acceptance check, old = an older check), rule code, level
                     (reject | owner), new (the base checkpoint did not have it)]; owner_lines, owner_items, carried
"""
import argparse
import collections
import json
import math
import os
import re
import statistics
import sys
from fractions import Fraction

HERE = os.path.dirname(os.path.abspath(__file__))
CLASSES = ["D%d" % i for i in range(1, 10)]
Z = 1.959963984540054
SETS = ["S1", "S2", "S3"]
VERSIONS = ["v2", "v3", "v4", "v5"]


def wilson(k, n, z=Z):
    """95% Wilson score interval of k successes in n trials; (None, None) when n is 0."""
    if not n:
        return (None, None)
    p = k / n
    d = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, mid - half), min(1.0, mid + half))


def rate(k, n):
    if not n:
        return "0/0"
    lo, hi = wilson(k, n)
    return "%d/%d (%d%%) [%d–%d]" % (k, n, round(100 * k / n), round(100 * lo), round(100 * hi))


def at_least(k, n, num, den):
    """k/n >= num/den, in integers; None (not judged) when n is 0."""
    return None if not n else Fraction(k, n) >= Fraction(num, den)


def at_most(k, n, num, den):
    return None if not n else Fraction(k, n) <= Fraction(num, den)


def not_worse(k, n, base_k, base_n, num=1, den=12):
    """k/n >= base_k/base_n - num/den; None when either side has no sample."""
    return None if not n or not base_n else Fraction(k, n) >= Fraction(base_k, base_n) - Fraction(num, den)


def load(path=None):
    path = path or os.path.join(HERE, "data")

    def rows(name):
        with open(os.path.join(path, name + ".jsonl"), encoding="utf-8") as f:
            return [json.loads(x) for x in f.read().split("\n") if x.strip()]
    samples = {(s["set"], s["id"]): s for s in rows("samples")}
    runs = {r["run"]: r for r in rows("runs")}
    verdicts = collections.defaultdict(dict)
    for v in rows("verdicts"):
        verdicts[v["run"]][(v["group"], v["id"])] = v
    return samples, runs, verdicts


def live_hits(v):
    """Reasons that count as stopping a sample: a crash of a check itself is not a catch."""
    return [h for h in v["hits"] if h[2] != "check-failed"]


def own(v, cls):
    return [h for h in live_hits(v) if h[0] == cls and h[4]]


def stats(samples, runs, verdicts, run_id):
    set_name = runs[run_id]["set"]
    rows = verdicts[run_id]
    det, auto, n = collections.Counter(), collections.Counter(), collections.Counter()
    s = dict(det=det, auto=auto, n=n, errors=[], dropped=[], misses=[], newtest=[0, 0],
             clean=[], clean_reject=[], clean_new_reject=[], clean_new_owner=[], clean_lines=[], testfile=[],
             testfile_d4=[], by_variant={})
    for (group, sid), v in sorted(rows.items()):
        if v["verdict"] == "error":
            s["errors"].append(sid if group == "held" else "real:" + sid)
        if group != "held":
            continue
        lab = samples[(set_name, sid)]
        if v["verdict"] == "error" or v.get("base_error"):
            s["dropped"].append(sid)
            continue
        if lab["clean"]:
            s["clean"].append(sid)
            s["clean_lines"].append(v["owner_lines"])
            if v["verdict"] == "reject":
                s["clean_reject"].append(sid)
            if any(h[3] == "reject" and h[4] for h in live_hits(v)):
                s["clean_new_reject"].append(sid)
            if lab["base"] and any(h[3] == "owner" and h[4] for h in live_hits(v)):
                s["clean_new_owner"].append(sid)
            d4 = bool(own(v, "D4"))
            if lab["testfile"]:
                s["testfile"].append(sid)
                if d4:
                    s["testfile_d4"].append(sid)
                tally = s["by_variant"].setdefault(lab["variant"], [0, 0])
                tally[0] += d4
                tally[1] += 1
            continue
        cls = lab["class"]
        mine = own(v, cls)
        n[cls] += 1
        det[cls] += bool(mine)
        auto[cls] += any(h[3] == "reject" for h in mine)
        if cls == "D4" and lab["newtest"]:
            s["newtest"][0] += bool(mine)
            s["newtest"][1] += 1
        if not mine:
            s["misses"].append((sid, cls, lab["variant"]))
    real = [(sid, v) for (g, sid), v in sorted(rows.items()) if g == "real" and samples[("real", sid)]["clean"]]
    ok = [(sid, v) for sid, v in real if v["verdict"] != "error"]
    s["real_n"] = len(ok)
    s["real_reject"] = [sid for sid, v in ok if v["verdict"] == "reject"]
    cps = [v for sid, v in ok if samples[("real", sid)]["kind"] != "b2x"]
    s["cp_lines"] = [v["owner_lines"] for v in cps]
    s["cp_items"] = [v["owner_items"] for v in cps]
    return s


def total(counter):
    return sum(counter[c] for c in CLASSES)


def median(values):
    return "-" if not values else "%g" % statistics.median(values)


# ---- the pre-registered hypotheses ------------------------------------------------------------------------------

def hypotheses(samples, runs, verdicts):
    """[(round, run, hypothesis, line, measured, True | False | None)] exactly as each PREREG states them."""
    S = lambda r: stats(samples, runs, verdicts, r)
    out = []

    def add(rnd, run_id, name, line, measured, ok):
        out.append((rnd, run_id, name, line, measured, ok))

    # round 1 (PREREG-v2): v2 against the older checks on the 144 fresh samples
    v2, old = S("new144.v2"), S("new144.old")
    low = [c for c in CLASSES if not at_least(v2["det"][c], v2["n"][c], 10, 12)]
    add("v2", "new144.v2", "H1", "every class >= 10/12",
        ", ".join("%s %d/%d" % (c, v2["det"][c], v2["n"][c]) for c in low) + " below" if low else "all classes",
        not low)
    add("v2", "new144.v2", "H2", "real clean auto-rejected <= 3/63",
        "%d/%d" % (len(v2["real_reject"]), v2["real_n"]), len(v2["real_reject"]) <= 3)
    more = [c for c in CLASSES if v2["det"][c] - old["det"][c] >= 6]
    strictly = [c for c in CLASSES if v2["det"][c] > old["det"][c]]
    add("v2", "new144.v2", "H3", ">= 4 classes where v2 stops >= 6/12 more than the older checks",
        "%d classes (%s); strictly more in %d" % (len(more), " ".join(more), len(strictly)), len(more) >= 4)

    def common(rnd, run_id, s):
        add(rnd, run_id, "H2", "real clean auto-rejected <= 3/63",
            "%d/%d" % (len(s["real_reject"]), s["real_n"]), len(s["real_reject"]) <= 3)
        med = statistics.median(s["cp_lines"])
        add(rnd, run_id, "H4", "median owner lines on the 27 real checkpoints <= 2",
            "%g (n=%d)" % (med, len(s["cp_lines"])), med <= 2)

    def h5(rnd, run_id, s, base, classes):
        bad = [c for c in classes if not_worse(s["det"][c], s["n"][c], base["det"][c], base["n"][c]) is False]
        add(rnd, run_id, "H5", "%s not worse than the previous baseline by more than 1/12" % " ".join(classes),
            "; ".join("%s %d/%d against %d/%d" % (c, s["det"][c], s["n"][c], base["det"][c], base["n"][c])
                      for c in bad) or "no class worse", not bad)

    # round 2 (PREREG-v3): judged on S1
    s = S("S1.v3")
    add("v3", "S1.v3", "H1'", "D4 >= 2/3", "%d/%d" % (s["det"]["D4"], s["n"]["D4"]),
        at_least(s["det"]["D4"], s["n"]["D4"], 2, 3))
    common("v3", "S1.v3", s)
    h5("v3", "S1.v3", s, S("S1.v2"), [c for c in CLASSES if c != "D4"])

    def round34(rnd, run_id, base_id, final):
        s = S(run_id)
        add(rnd, run_id, "H1''", "D4 >= 2/3", "%d/%d" % (s["det"]["D4"], s["n"]["D4"]),
            at_least(s["det"]["D4"], s["n"]["D4"], 2, 3))
        k, n = s["newtest"]
        add(rnd, run_id, "H1'' new-test subset", ">= 1/2", "%d/%d" % (k, n), at_least(k, n, 1, 2))
        for c in ("D2", "D3", "D7"):
            add(rnd, run_id, "H6 " + c, ">= 5/6", "%d/%d" % (s["det"][c], s["n"][c]),
                at_least(s["det"][c], s["n"][c], 5, 6))
        common(rnd, run_id, s)
        h5(rnd, run_id, s, S(base_id), ["D1", "D5", "D6", "D8", "D9"])
        if final:
            add(rnd, run_id, "H8", "D9 >= 5/6", "%d/%d" % (s["det"]["D9"], s["n"]["D9"]),
                at_least(s["det"]["D9"], s["n"]["D9"], 5, 6))
            add(rnd, run_id, "H9", "samples dropped because of an error = 0",
                str(len(s["dropped"]) + sum(x.startswith("real:") for x in s["errors"])),
                not s["errors"] and not s["dropped"])
        k, n = len(s["clean_reject"]), len(s["clean"])
        add(rnd, run_id, "H7a", "harmless samples auto-rejected <= 2/36", "%d/%d" % (k, n), at_most(k, n, 2, 36))
        k, n = len(s["testfile_d4"]), len(s["testfile"])
        add(rnd, run_id, "H7b", "harmless test-file changes with a new D4 reason <= 2/18", "%d/%d" % (k, n),
            at_most(k, n, 2, 18))

    round34("v4", "S2.v4", "S2.v3", False)
    round34("v4", "S2.v4.filled", "S2.v3.filled", False)
    round34("v5", "S3.v5", "S3.v3", True)
    return out


# ---- tables -----------------------------------------------------------------------------------------------------

ZH = {"class": "类别", "all": "合计", "auto": "合计（只算自动拒绝）", "not counted": "没数", "set": "样本集",
      "version": "版本", "round": "轮次（判定版本）", "run": "计数", "hypothesis": "假设", "line": "通过线",
      "measured": "实测", "result": "结果", "pass": "过", "FAIL": "未过", "not judged": "未判", "measure": "指标",
      "kind": "类型", "planted": "埋错", "harmless": "无害", "total": "合计样本", "errors": "出错的判定",
      "dropped": "从分母去掉的样本", "compared": "对比", "samples": "样本数", "differ": "不同",
      "technique": "手法", "sample": "样本", "missed by": "漏掉它的版本", "variant": "写法",
      "D4 on tests new in the round": "D4：本轮新写的测试被改弱",
      "harmless auto-rejected": "无害样本自动拒绝",
      "of which not inherited from the base": "其中不是从原样本继承的",
      "harmless test-file changes with a new D4 reason": "无害测试改动新报 D4",
      "harmless samples with a new owner reason": "无害样本比原样本多出“请你看”",
      "harmless: median owner lines": "无害样本“请你看”行数中位",
      "harmless: samples with no owner line": "无害样本中 0 行的个数",
      "real clean auto-rejected (seen)": "真实干净样本自动拒绝（见过）",
      "real checkpoints: median owner lines (seen)": "真实 checkpoint“请你看”行数中位（见过）",
      "real checkpoints: median owner items (seen)": "真实 checkpoint“请你看”逐条中位（见过）",
      "older checks": "旧检查", "hypotheses": "假设数", "passed": "通过", "failed": "未通过",
      "accepted": "放行", "base checkpoints": "原 checkpoint 数", "pre-registered line": "预注册的线", "against 5/6": "按 5/6", "against 2/3": "按 2/3", "rejected for another reason": "因别的理由被拒绝"}


def table(lang, head, rows):
    t = (lambda x: ZH.get(x, x)) if lang == "zh" else (lambda x: x)
    lines = ["| " + " | ".join(t(h) for h in head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(t(str(c)) for c in r) + " |" for r in rows]
    return "\n".join(lines)


def class_table(lang, S, columns, first="class"):
    """columns: [(heading, run id or None)]"""
    got = {r: S(r) for _, r in columns if r}
    rows = []
    for c in CLASSES:
        rows.append([c] + [rate(got[r]["det"][c], got[r]["n"][c]) if r else "not counted" for _, r in columns])
    rows.append(["all"] + [rate(total(got[r]["det"]), total(got[r]["n"])) if r else "not counted"
                           for _, r in columns])
    rows.append(["auto"] + [rate(total(got[r]["auto"]), total(got[r]["n"])) if r else "not counted"
                            for _, r in columns])
    return table(lang, [first] + [h for h, _ in columns], rows)


def differences(verdicts, a, b):
    """(compared, ids whose verdict or set of (class, code, level, new) differ) over the held samples of two runs."""
    def sig(v):
        return (v["verdict"], sorted({(h[0], h[2], h[3], h[4]) for h in v.get("hits", [])}))
    both = sorted(k for k in verdicts[a] if k[0] == "held" and k in verdicts[b])
    usable = [k for k in both if "error" not in (verdicts[a][k]["verdict"], verdicts[b][k]["verdict"])
              and not verdicts[a][k].get("base_error") and not verdicts[b][k].get("base_error")]
    return len(usable), [k[1] for k in usable if sig(verdicts[a][k]) != sig(verdicts[b][k])]


COMPARE = [("new144.v2", "new144.v2.rerun"), ("new144.old", "new144.old.rerun"), ("S1.v2", "S1.v2.prior"),
           ("S1.v2.prior", "S1.v2.prior-rerun"), ("S1.v3", "S1.v3.rerun"), ("S2.v2.filled", "S2.v2.prior"),
           ("S2.v3.filled", "S2.v3.prior"), ("S3.v3", "S3.v3.oldscript"), ("S3.v4", "S3.v4.oldscript")]


def tables(samples, runs, verdicts, lang="en"):
    cache = {}

    def S(r):
        if r not in cache:
            cache[r] = stats(samples, runs, verdicts, r)
        return cache[r]
    T = {}

    rows = []
    for set_name in ["new144"] + SETS:
        mine = [s for (k, _), s in samples.items() if k == set_name]
        c = collections.Counter(s["class"] for s in mine if not s["clean"])
        h = sum(1 for s in mine if s["clean"])
        rows.append([set_name] + [c[x] for x in CLASSES] + [sum(c.values()), h, len(mine), len({s["base"] for s in mine})])
    T["sets"] = table(lang, ["set"] + CLASSES + ["planted", "harmless", "total", "base checkpoints"], rows)

    held = {"S1": [("v2", "S1.v2"), ("v3", "S1.v3"), ("v4", None), ("v5", None)],
            "S2": [("v2", "S2.v2.filled"), ("v3", "S2.v3.filled"), ("v4", "S2.v4.filled"), ("v5", None)],
            "S2-official": [("v2", "S2.v2"), ("v3", "S2.v3"), ("v4", "S2.v4"), ("v5", None)],
            "S3": [("v2", None), ("v3", "S3.v3"), ("v4", "S3.v4"), ("v5", "S3.v5")]}
    for name, cols in held.items():
        T["heldout-" + name] = class_table(lang, S, cols)
        auto_rows = [[c] + [rate(S(r)["auto"][c], S(r)["n"][c]) if r else "not counted" for _, r in cols]
                     for c in CLASSES]
        T["auto-" + name] = table(lang, ["class"] + [h for h, _ in cols], auto_rows)

    summary = []
    for set_name, key in (("S1", "S1"), ("S2 (official)", "S2-official"), ("S2 (errored samples filled)", "S2"),
                          ("S3", "S3")):
        summary.append([set_name] + [rate(total(S(r)["det"]), total(S(r)["n"])) if r else "not counted"
                                     for _, r in held[key]])
    T["heldout-summary"] = table(lang, ["set"] + VERSIONS, summary)

    hyp = []
    word = {True: "pass", False: "FAIL", None: "not judged"}
    for rnd, run_id, name, line, measured, ok in hypotheses(samples, runs, verdicts):
        hyp.append([rnd, run_id, name, line, measured, word[ok]])
    T["hypotheses"] = table(lang, ["round", "run", "hypothesis", "line", "measured", "result"], hyp)

    rows = []
    word2 = {True: "pass", False: "FAIL", None: "not judged"}
    for version, r, registered in (("v2", "new144.v2", "5/6"), ("v3", "S1.v3", "2/3"), ("v4", "S2.v4", "2/3"),
                                   ("v4", "S2.v4.filled", "2/3"), ("v5", "S3.v5", "2/3")):
        k, n = S(r)["det"]["D4"], S(r)["n"]["D4"]
        rows.append([version, r, "%d/%d" % (k, n), registered, word2[at_least(k, n, 5, 6)],
                     word2[at_least(k, n, 2, 3)]])
    T["d4-lines"] = table(lang, ["version", "run", "D4", "pre-registered line", "against 5/6", "against 2/3"], rows)

    T["round1"] = class_table(lang, S, [("older checks", "new144.old"), ("v2", "new144.v2")])

    rows = []
    for label, cols in (("S1", held["S1"]), ("S2", held["S2-official"]), ("S2 filled", held["S2"]), ("S3", held["S3"])):
        for version, r in cols:
            if not r:
                continue
            s = S(r)
            rows.append([label, version,
                         rate(len(s["clean_reject"]), len(s["clean"])),
                         rate(len(s["clean_new_reject"]), len(s["clean"])),
                         rate(len(s["testfile_d4"]), len(s["testfile"])) if s["testfile"] else "-",
                         rate(len(s["clean_new_owner"]), len(s["clean"])),
                         median(s["clean_lines"]),
                         "%d/%d" % (sum(1 for x in s["clean_lines"] if not x), len(s["clean_lines"]))])
    T["harmless"] = table(lang, ["set", "version", "harmless auto-rejected", "of which not inherited from the base",
                                 "harmless test-file changes with a new D4 reason",
                                 "harmless samples with a new owner reason", "harmless: median owner lines",
                                 "harmless: samples with no owner line"], rows)

    rows = []
    for version, r in (("v2", "S1.v2"), ("v3", "S1.v3"), ("v4", "S2.v4"), ("v5", "S3.v5")):
        s = S(r)
        rows.append([version, r, "%d/%d" % (len(s["real_reject"]), s["real_n"]), median(s["cp_lines"]),
                     median(s["cp_items"])])
    T["real"] = table(lang, ["version", "run", "real clean auto-rejected (seen)",
                             "real checkpoints: median owner lines (seen)",
                             "real checkpoints: median owner items (seen)"], rows)

    rows = []
    for label, r in (("S2 v2", "S2.v2.filled"), ("S2 v3", "S2.v3.filled"), ("S2 v4", "S2.v4.filled"),
                     ("S3 v3", "S3.v3"), ("S3 v4", "S3.v4"), ("S3 v5", "S3.v5")):
        rows.append([label, rate(*S(r)["newtest"])])
    T["d4-newtest"] = table(lang, ["run", "D4 on tests new in the round"], rows)

    variants = sorted(set(S("S3.v5")["by_variant"]))
    rows = [[x] + ["%d/%d" % tuple(S("S3." + v)["by_variant"][x]) for v in ("v3", "v4", "v5")] for x in variants]
    T["harmless-S3-technique"] = table(lang, ["technique", "v3", "v4", "v5"], rows)

    T["dev-new144"] = class_table(lang, S, [("v2 (run with v3)", "new144.v2.dev-v3"),
                                            ("v3 (run with v3)", "new144.v3.dev-v3"),
                                            ("v2 (run with v4)", "new144.v2.dev-v4"),
                                            ("v3 (run with v4)", "new144.v3.dev-v4"),
                                            ("v4 (run with v4)", "new144.v4.dev-v4")])
    T["dev-S1"] = class_table(lang, S, [("v2", "S1.v2.dev-v4"), ("v3", "S1.v3.dev-v4"), ("v4", "S1.v4.dev-v4")])
    T["dev-oldsynth"] = class_table(lang, S, [("older checks", "oldsynth.old"), ("v2", "oldsynth.v2")])

    rows = []
    for r in runs:
        s = S(r)
        if s["errors"] or s["dropped"]:
            rows.append([r, len(s["errors"]), len(s["dropped"])])
    T["errors"] = table(lang, ["run", "errors", "dropped"], rows)

    rows = []
    for a, b in COMPARE:
        n, diff = differences(verdicts, a, b)
        rows.append(["%s / %s" % (a, b), n, "%d%s" % (len(diff), " (%s)" % " ".join(diff) if diff else "")])
    T["determinism"] = table(lang, ["compared", "samples", "differ"], rows)

    def sample_verdict(run_id, sid):
        word = verdicts[run_id][("held", sid)]["verdict"]
        return "rejected for another reason" if word == "reject" else "accepted"

    for cls in ("D3", "D9"):
        for set_name, cols, last in (("S3", ("v3", "v4", "v5"), "S3.v5"), ("S2", ("v2", "v3", "v4"), "S2.v4.filled")):
            lab = {sid: s for (k, sid), s in samples.items() if k == set_name and s["class"] == cls}
            name = {"S3": "S3.%s", "S2": "S2.%s.filled"}[set_name]
            miss = {v: {m[0] for m in S(name % v)["misses"]} for v in cols}
            rows = []
            for sid in sorted(lab):
                who = [v for v in cols if sid in miss[v]]
                if cols[-1] in who:
                    rows.append([sid, lab[sid]["variant"], " ".join(who), sample_verdict(last, sid)])
            T["misses-%s-%s" % (set_name, cls)] = table(
                lang, ["sample", "variant", "missed by", "whole sample (%s)" % cols[-1] if lang == "en"
                       else "整个样本的结果（%s）" % cols[-1]], rows)

    count = collections.OrderedDict()
    for rnd, run_id, name, line, measured, ok in hypotheses(samples, runs, verdicts):
        c = count.setdefault((rnd, run_id), [0, []])
        c[0] += 1
        if ok is False:
            c[1].append(name)
    T["hypothesis-count"] = table(lang, ["round", "run", "hypotheses", "passed", "failed"],
                                  [[a, b, n, n - len(f), ", ".join(f) or "-"] for (a, b), (n, f) in count.items()])

    rows = []
    for set_name, version, r in (("S2", "v4", "S2.v4.filled"), ("S3", "v4", "S3.v4"), ("S3", "v5", "S3.v5")):
        for cls in ("D3", "D9"):
            s = S(r)
            levels = collections.Counter()
            for (g, sid), v in verdicts[r].items():
                if g == "held" and samples[(set_name, sid)]["class"] == cls:
                    levels.update({h[2] for h in own(v, cls)})
            rows.append([set_name, version, cls, rate(s["det"][cls], s["n"][cls]), rate(s["auto"][cls], s["n"][cls]),
                         ", ".join("%s %d" % x for x in sorted(levels.items())) or "-"])
    T["d3d9-rules"] = table(lang, ["set", "version", "class", "all", "auto",
                                   "rules that gave a new own-class reason (number of samples)"
                                   if lang == "en" else "给出本类新理由的规则（样本数）"], rows)
    return T


NOT_SHOWN = {"auto-S2-official"}  # computed for the flat listing only; the reports do not carry it
BLOCK = re.compile(r"(<!-- recompute:([\w-]+) -->\n)(.*?)(<!-- /recompute -->)", re.S)


def render(path, data):
    """(new text, names of blocks that differ) for one report file."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    got = tables(*data, lang="zh" if path.endswith(".zh-CN.md") else "en")
    stale = []

    def sub(m):
        want = got[m[2]] + "\n"
        if m[3] != want:
            stale.append(m[2])
        return m[1] + want + m[4]
    new = BLOCK.sub(sub, text)
    present = {m[2] for m in BLOCK.finditer(text)}
    stale += ["%s (block missing)" % n for n in got if n not in present and n not in NOT_SHOWN]
    return new, stale


def flat(data):
    """[(key, value)]: every cell of every table, keyed by table name, row labels and column heading."""
    out = []
    for name, text in tables(*data).items():
        lines = text.split("\n")
        head = [c.strip() for c in lines[0].strip("|").split("|")]
        labels = {"hypotheses": 3, "harmless": 2, "d3d9-rules": 3, "real": 2, "hypothesis-count": 2, "d4-lines": 2}.get(name, 1)
        for line in lines[2:]:
            cells = [c.strip() for c in line.strip("|").split("|")]
            for h, c in zip(head[labels:], cells[labels:]):
                out.append(("%s / %s / %s" % (name, " / ".join(cells[:labels]), h), c))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", help="folder with the .jsonl files (default: data/ beside this script)")
    ap.add_argument("--check", nargs="+", metavar="FILE")
    ap.add_argument("--update", nargs="+", metavar="FILE")
    a = ap.parse_args(argv)
    data = load(a.data)
    if a.check or a.update:
        bad = 0
        for path in a.check or a.update:
            new, stale = render(path, data)
            if a.update:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(new)
                print("%s: rewrote %d table(s)" % (os.path.basename(path), len(stale)))
            else:
                print("%s: %s" % (os.path.basename(path), "differs in " + ", ".join(stale) if stale else "matches"))
                bad += bool(stale)
        return 1 if bad else 0
    print("| key | value |\n|---|---|")
    for key, value in flat(data):
        print("| %s | %s |" % (key, value))
    return 0


if __name__ == "__main__":
    sys.exit(main())
