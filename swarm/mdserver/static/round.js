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
  function cell(tr, text, cls) {
    const td = document.createElement("td");
    td.textContent = text === null || text === undefined ? "-" : String(text);
    if (cls) td.className = cls;
    tr.appendChild(td);
    return td;
  }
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
      const tr = document.createElement("tr");
      cell(tr, x.lane, "mono");
      if (h.error) { cell(tr, "读不了这条线的记录：" + h.error); tb.appendChild(tr); return; }
      const b = h.beat;
      const now = h.running ? (b ? b.text : "正在跑") + (b && b.quiet ? "（安静太久）" : "") + (h.quiet_problem ? "；" + h.quiet_problem : "") : "没有在跑";
      cell(tr, now, b && b.quiet ? "disagrees" : "");
      cell(tr, h.runs);
      cell(tr, usd(h.usd) + (h.unknown_cost_runs ? " + " + h.unknown_cost_runs + " 次未知" : ""));
      const l = h.last;
      cell(tr, l ? "exit " + (l.exit === null ? "?" : l.exit) + (l.stopped ? "，" + l.stopped : "") + (l.subtype ? "，" + l.subtype : "") +
        (l.cost_usd === null || l.cost_usd === undefined ? "，花费未知" : "，" + usd(l.cost_usd)) + (l.at ? "，" + l.at : "") : "-", l && l.failed ? "disagrees" : "");
      cell(tr, l && l.refused ? l.refused_total + "（guard " + l.refused.guard + "，permission " + l.refused.permission + "，classifier " + l.refused.classifier +
        (l.refused.builtin ? "，builtin " + l.refused.builtin : "") + "）" + (l.refused.first.length ? "：" + l.refused.first.join(" | ") : "") : "-");
      cell(tr, l && l.reason ? (l.reason.text || "") + (l.reason.login ? "  登录失效：claude 没有登录，先在终端里 claude auth login，再启动" : "") : "-",
        l && l.reason && l.reason.login ? "disagrees" : "");
      cell(tr, h.done ? "在" : "不在");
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
      const tr = document.createElement("tr");
      cell(tr, ln.name, "mono");
      const st = cell(tr, x.shown_state || x.state || "未查", x.shown_class || (x.state ? "state-" + x.state : ""));
      if (x.why) st.title = x.why;
      cell(tr, x.window || ln.tmux_target, "mono");
      cell(tr, x.worktree);
      cell(tr, x.checkpoint ? x.checkpoint + (x.restart ? " (RESTART)" : "") : "-");
      cell(tr, totals(x.queue));
      cell(tr, ln.session_name + (x.name_ok === false ? " ≠ " + x.agent_name : ""));
      cell(tr, ln.branch, "mono");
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
        const tr = document.createElement("tr");
        cell(tr, x.lane, "mono"); cell(tr, x.checkpoint); cell(tr, x.sums, x.sums === "MISMATCH" ? "disagrees" : "");
        cell(tr, x.items); cell(tr, x.jev_verdict, String(x.jev_verdict).startsWith("DISAGREES") ? "disagrees" : "");
        cell(tr, x.note);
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
      renderLanes(s.lanes);
      renderHeadless(s.lanes, s.headless);
      $("state").textContent = "updated " + new Date().toLocaleTimeString();
    } catch (e) { show(String(e.message || e)); $("state").textContent = ""; }
  }
  $("refresh").addEventListener("click", refresh);
  load();
})();
