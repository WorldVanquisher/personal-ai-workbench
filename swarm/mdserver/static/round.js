"use strict";
// Read-only round board: GET only. Every value goes into the page as text (textContent), never as HTML.
(function () {
  const $ = (id) => document.getElementById(id);
  function show(err) { const e = $("error"); e.hidden = !err; e.textContent = err || ""; }
  async function get(path) {
    const r = await fetch(path, { credentials: "same-origin" });
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || r.status);
    return d;
  }
  // A phone shows each row as a card (round.css, width <= 640): the column name travels with the value as data-label, and a
  // long text is a <details>: open on a wide screen (it looks as before), closed on a phone. Tab and Enter/Space open it.
  const narrow = window.matchMedia("(max-width: 640px)");
  function setFolds() { document.querySelectorAll("details.fold").forEach((d) => { d.open = !narrow.matches; }); }
  if (narrow.addEventListener) narrow.addEventListener("change", setFolds);
  // What you opened or closed survives a refresh (PAIR28): a fold is known by table + lane + column. Just before the rows are
  // drawn again the page reads which folds are open (`saved`), the new folds start from that; a lane that is gone is simply not
  // read again. Only in this page's memory: nothing goes to any browser storage. Crossing the breakpoint (setFolds) sets every fold to the default, as before.
  const rowKey = new WeakMap(), foldKey = new WeakMap();
  let saved = new Map();
  function snapshot() {
    const was = document.activeElement, wasFold = was && was.parentNode && foldKey.has(was.parentNode) ? foldKey.get(was.parentNode) : null;
    saved = new Map();
    document.querySelectorAll("details.fold").forEach((d) => { if (foldKey.has(d)) saved.set(foldKey.get(d), d.open); });
    return wasFold;
  }
  function refocus(key) {
    if (key === null) return;
    const d = Array.from(document.querySelectorAll("details.fold")).find((x) => foldKey.get(x) === key);
    if (d && d.firstChild && d.firstChild.focus) d.firstChild.focus();
  }
  function row(table, lane) { const tr = document.createElement("tr"); tr.setAttribute("role", "row"); rowKey.set(tr, [table, lane]); return tr; }
  function cell(tr, text, cls, label, fold) {
    const td = document.createElement("td");
    td.setAttribute("role", "cell");
    if (label) td.setAttribute("data-label", label);
    const t = text === null || text === undefined ? "-" : String(text);
    if (fold && t !== "-") {
      const d = document.createElement("details");
      d.className = "fold";
      const key = JSON.stringify((rowKey.get(tr) || []).concat([label]));
      foldKey.set(d, key);
      d.open = saved.has(key) ? saved.get(key) : !narrow.matches;
      const sm = document.createElement("summary");
      sm.textContent = label + (fold === true ? "" : "：" + fold);
      const body = document.createElement("div");
      body.textContent = t;
      d.appendChild(sm); d.appendChild(body);
      td.appendChild(d);
      td.classList.add("has-fold");
    } else td.textContent = t;
    if (cls) td.classList.add(...cls.split(" ").filter(Boolean));
    tr.appendChild(td);
    return td;
  }
  // The state of a headless lane in plain words: the state is round_wait.hl_state, sent by the server as `hl`.
  const HL = {
    "done": ["已交", "hl-done"], "no-done": ["⚠ 跑完了，但没有 DONE", "hl-no-done"], "failed": ["⚠ 失败", "hl-bad"],
    "login": ["⚠ 登录失效", "hl-bad"], "killed": ["⚠ 中途被杀", "hl-bad"], "running": ["在跑", "hl-running"], "never": ["没开始", "hl-never"],
  };
  function hlWord(h) { return h && h.hl && HL[h.hl] ? HL[h.hl] : null; }
  function totals(q) {
    if (!q) return "-";
    if (q.error) return q.error;
    return "done " + (q.done || 0) + " / todo " + (q.todo || 0) + (q.next ? " · next " + q.next : "");
  }
  function renderPause(p) {
    const e = $("paused");
    e.hidden = !p;
    e.textContent = p ? "已暂停（" + p.paused_at + (p.mode === "now" ? "，--now" : "") + "，pai round pause）。恢复顺序（暂停时记下）：" +
      (p.resume_order.map((s, i) => (i + 1) + ". " + s).join("；") || "（没有 lane）") + "。继续在终端里：pai round resume --write" : "";
  }
  // The usage limits, in the words `pai round status` prints (the server builds the text with the same function): shown above the
  // headless runs; no reading, no line.
  function renderQuota(text) {
    const e = $("quota"), t = typeof text === "string" ? text.trim() : "";
    e.hidden = !t;
    e.textContent = t;
  }
  function usd(x) { return (typeof x === "number" ? x.toFixed(4) : "?") + " USD"; }
  function renderHeadless(rows, total) {
    const any = !!total;
    $("headless-section").hidden = !any;
    const tb = $("headless").querySelector("tbody");
    tb.textContent = "";
    if (!any) return;
    $("headless-total").textContent = "整轮合计 " + usd(total.usd) + "（预算线按这个数算；其中无头运行 " + usd(total.headless_usd) + "），无头运行 " + total.runs + " 次，" + total.running + " 条正在跑" +
      (total.unknown_cost_runs ? "；另有 " + total.unknown_cost_runs + " 次花费未知（不在合计里）" : "") +
      (total.pause_at_usd !== null && total.pause_at_usd !== undefined ? "；[budget] pause_at_usd = " + total.pause_at_usd + (total.over ? "（已到）" : "")
        : "；[budget] pause_at_usd 未设置") + (total.pause_problem ? "；" + total.pause_problem : "");
    (rows || []).forEach((x) => {
      const h = x.headless;
      if (!h) return;
      const tr = row("headless", x.lane);
      cell(tr, x.lane, "mono", "lane");
      if (h.error) { cell(tr, "读不了这条线的记录：" + h.error, "", "记录"); tb.appendChild(tr); return; }
      const w = hlWord(h);
      cell(tr, w ? w[0] : "-", w ? w[1] : "", "结果");
      if (w && (w[1] === "hl-no-done" || w[1] === "hl-bad")) tr.classList.add("attn");
      const b = h.beat;
      const now = h.running ? (b ? b.text : "正在跑") + (b && b.quiet ? "（安静太久）" : "") + (h.quiet_problem ? "；" + h.quiet_problem : "") : "没有在跑";
      cell(tr, now, b && b.quiet ? "disagrees" : "", "现在");
      cell(tr, h.runs, "", "运行次数");
      cell(tr, usd(h.usd) + (h.unknown_cost_runs ? " + " + h.unknown_cost_runs + " 次未知" : ""), "", "累计花费");
      const l = h.last;
      cell(tr, l ? "exit " + (l.exit === null ? "?" : l.exit) + (l.stopped ? "，" + l.stopped : "") + (l.subtype ? "，" + l.subtype : "") +
        (l.cost_usd === null || l.cost_usd === undefined ? "，花费未知" : "，" + usd(l.cost_usd)) + (l.at ? "，" + l.at : "") : "-", l && l.failed ? "disagrees" : "", "上一次");
      cell(tr, l && l.refused ? l.refused_total + "（guard " + l.refused.guard + "，permission " + l.refused.permission + "，classifier " + l.refused.classifier +
        (l.refused.builtin ? "，builtin " + l.refused.builtin : "") + "）" + (l.refused.first.length ? "：" + l.refused.first.join(" | ") : "") : "-", "", "被拒的调用", l && l.refused ? String(l.refused_total) : "");
      cell(tr, l && l.reason ? (l.reason.text || "") + (l.reason.login ? "  claude 的登录已失效：先在终端里 claude auth login，再启动" : "") : "-",
        l && l.reason && l.reason.login ? "disagrees" : "", "claude 的原话", true);
      cell(tr, h.done ? "在" : "不在", h.done ? "" : "disagrees", "DONE");
      tb.appendChild(tr);
    });
  }
  let lanes = [];
  function renderLanes(rows) {
    const by = {};
    (rows || []).forEach((x) => { by[x.lane] = x; });
    const tb = $("lanes").querySelector("tbody");
    tb.textContent = "";
    lanes.forEach((ln) => {
      const x = by[ln.name] || {};
      const tr = row("lanes", ln.name);
      cell(tr, ln.name, "mono", "lane");
      const w = hlWord(x.headless);
      const st = cell(tr, (x.shown_state || x.state || "未查") + (w ? " · " + w[0] : ""),
        (x.shown_class || (x.state ? "state-" + x.state : "")) + (w ? " " + w[1] : ""), "状态");
      if (w && (w[1] === "hl-no-done" || w[1] === "hl-bad")) tr.classList.add("attn");
      if (x.why) st.title = x.why;
      cell(tr, x.window || ln.tmux_target, "mono", "tmux", true);
      cell(tr, x.worktree, "", "worktree", true);
      cell(tr, x.checkpoint ? x.checkpoint + (x.restart ? " (RESTART)" : "") : "-", "", "checkpoint");
      cell(tr, totals(x.queue), "", "queue");
      cell(tr, ln.session_name + (x.name_ok === false ? " ≠ " + x.agent_name : ""), "", "会话名", true);
      cell(tr, ln.branch, "mono", "分支", true);
      tb.appendChild(tr);
    });
  }
  async function load() {
    try {
      $("state").textContent = "loading…";
      const b = await get("/api/round/board");
      lanes = b.lanes;
      renderPause(b.pause);
      const dl = $("round");
      dl.textContent = "";
      Object.entries(b.round).forEach(([k, v]) => {
        if (v === null || v === undefined) return;
        const dt = document.createElement("dt"); dt.textContent = k;
        const dd = document.createElement("dd"); dd.textContent = String(v);
        dl.appendChild(dt); dl.appendChild(dd);
      });
      const ul = $("decisions");
      ul.textContent = "";
      b.decisions.forEach((d) => {
        const li = document.createElement("li");
        li.textContent = d.id + " " + d.title + (d.text ? "：" + d.text : "") + "  [sha " + d.sha + ", " + d.sheet + "]" +
          (d.fields.recommendation ? "  推荐：" + d.fields.recommendation : "") + (d.fields.default ? "  默认：" + d.fields.default : "");
        ul.appendChild(li);
      });
      if (!b.decisions.length) { const li = document.createElement("li"); li.textContent = "（没有）"; ul.appendChild(li); }
      const ct = $("collect").querySelector("tbody");
      ct.textContent = "";
      ((b.collect && b.collect.lanes) || []).forEach((x) => {
        const tr = row("collect", x.lane);
        cell(tr, x.lane, "mono", "lane"); cell(tr, x.checkpoint, "", "checkpoint"); cell(tr, x.sums, x.sums === "MISMATCH" ? "disagrees" : "", "SHA256SUMS");
        cell(tr, x.items, "", "Items"); cell(tr, x.jev_verdict, String(x.jev_verdict).startsWith("DISAGREES") ? "disagrees" : "", "JEV");
        cell(tr, x.note, "", "说明", true);
        ct.appendChild(tr);
      });
      renderLanes(null);
      await refresh();
      show(null);
    } catch (e) { show(String(e.message || e)); }
  }
  async function refresh() {
    try {
      $("state").textContent = "reading tmux…";
      const s = await get("/api/round/status");
      renderPause(s.pause);
      const focused = snapshot();
      renderQuota(s.quota_text);
      renderLanes(s.lanes);
      renderHeadless(s.lanes, s.headless);
      refocus(focused);
      $("state").textContent = "updated " + new Date().toLocaleTimeString();
    } catch (e) { show(String(e.message || e)); $("state").textContent = ""; }
  }
  $("refresh").addEventListener("click", refresh);
  load();
})();
