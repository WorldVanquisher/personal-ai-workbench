"use strict";
// The one decision page of a round (R7-INB-011, AC-3, AC-6) and the rules panel (B3 §3).
// Every value goes into the page as text (textContent), never as HTML. Every POST carries the CSRF header
// and the exact sha256 this page showed; the server refuses anything else.
(function () {
  const $ = (id) => document.getElementById(id);
  const qs = new URLSearchParams(location.search);
  const roundQ = qs.get("round") ? "round=" + encodeURIComponent(qs.get("round")) : "";
  let csrf = "";

  function show(err) { const e = $("error"); e.hidden = !err; e.textContent = err || ""; }
  function status(t) { $("state").textContent = t || ""; }
  async function api(method, path, body) {
    const opt = { method, credentials: "same-origin", headers: { "X-PAI-CSRF": csrf } };
    if (body !== undefined) { opt.body = JSON.stringify(body); opt.headers["Content-Type"] = "application/json"; }
    const r = await fetch(path, opt);
    let d = {};
    try { d = await r.json(); } catch (e) { d = { error: String(r.status) }; }
    if (!r.ok) throw new Error(d.error || r.status);
    return d;
  }
  const get = (p) => api("GET", p + (roundQ ? (p.includes("?") ? "&" : "?") + roundQ : ""));
  const post = (p, b) => api("POST", p, Object.assign({ round: qs.get("round") || "" }, b));

  function el(tag, text, cls) {
    const e = document.createElement(tag);
    if (text !== undefined && text !== null) e.textContent = String(text);
    if (cls) e.className = cls;
    return e;
  }
  function facts(dl, rows) {
    rows.forEach(([k, v]) => { if (v === undefined || v === null || v === "") return; dl.appendChild(el("dt", k)); dl.appendChild(el("dd", v)); });
  }
  function diffBlock(text) {
    const pre = el("pre", null, "diff");
    String(text || "").split("\n").forEach((ln) => {
      const s = el("span", ln + "\n", ln.startsWith("+") && !ln.startsWith("+++") ? "add" : ln.startsWith("-") && !ln.startsWith("---") ? "del" : "");
      pre.appendChild(s);
    });
    return pre;
  }
  function button(text, cls, fn) {
    const b = el("button", text, cls);
    b.type = "button";
    b.addEventListener("click", async () => {
      b.disabled = true;
      try { await fn(); } catch (e) { show(String(e.message || e)); } finally { b.disabled = false; }
    });
    return b;
  }
  function jevText(j) {
    if (!j || j.state !== "ok") return "无（" + ((j && j.state) || "off") + "）";
    return "冲突 " + j.conflict.toFixed(2) + " · 歧义 " + j.ambiguity.toFixed(2) + "（只用来排序；只和同语言的比）";
  }

  // ---- pending: proposals ------------------------------------------------------------------
  function proposalCard(p, sheetItem) {
    const c = el("article", null, "card" + (p.status === "stale" ? " stale" : ""));
    c.id = "p-" + p.id;
    const h = el("header");
    h.appendChild(el("span", p.id, "id"));
    h.appendChild(el("strong", p.title));
    h.appendChild(el("span", p.lane + " · " + p.layer + " · " + p.status, "muted"));
    if (p.jev && p.jev.lang) h.appendChild(el("span", p.jev.lang, "lang"));
    c.appendChild(h);
    const dl = el("dl");
    facts(dl, [["改哪里", (p.targets || []).join(", ")], ["为什么", p.why], ["改什么", p.change], ["不批的话", p.if_rejected],
      ["影响的 lane", (p.affects || []).map((a) => a.lane + "（" + a.why + "）").join("；") || "无"],
      ["能不能打上", "base " + p.applies.at_base + " · head " + p.applies.at_head],
      ["和现有规则冲突", (p.conflicts || []).map((x) => x.file + ":" + x.line + " " + (x.text || x.rule) + "（" + x.note + "）").join("；") || "无"],
      ["JEV", jevText(p.jev)], ["提醒", (p.lint || []).map((w) => w.message).join("；")],
      ["文件", p.file], ["封存", (p.checkpoint || "") + " " + (p.sealed_at || "")]]);
    c.appendChild(dl);
    c.appendChild(el("div", p.diff_is + (p.diff_truncated ? "（只显示前一部分）" : ""), "muted"));
    c.appendChild(diffBlock(p.diff));
    const shaLine = el("p");
    shaLine.appendChild(el("span", "你批的是 sealed_sha256 "));
    shaLine.appendChild(el("span", p.sealed_sha256, "sha"));
    c.appendChild(shaLine);
    if (p.status === "stale") {
      c.appendChild(el("p", "封存之后内容被改过（approval: stale），不能批。拒绝它，或者让 worker 交一个新 id 的提议。", "banner warn"));
    }
    if (sheetItem) c.appendChild(el("p", "决策单 " + sheetItem.sheet + " 里有同一 id 的一项：点下面的按钮会同时勾掉它（勾决策单本身不算批准）。", "muted"));
    const reason = el("input"); reason.type = "text"; reason.placeholder = "拒绝或修改的理由（拒绝必填）";
    const edit = el("textarea"); edit.value = p.diff || ""; edit.hidden = true; edit.setAttribute("aria-label", "你改过的 patch");
    const acts = el("div", null, "actions");
    const answer = sheetItem ? { sheet: sheetItem.sheet, sha: sheetItem.sha } : undefined;
    async function act(action, extra) {
      const verb = { approve: "批准", reject: "拒绝", modify: "按你的 patch 修改并批准" }[action];
      if (!window.confirm(verb + " " + p.id + "？\nsealed_sha256 " + p.sealed_sha256)) return;
      const r = await post("/api/rules/decide", Object.assign({ id: p.id, file: p.file, action, expect_sha: p.sealed_sha256,
        reason: reason.value || undefined, answer }, extra || {}));
      status(p.id + "：" + r.state + (r.answer ? "；决策单 " + r.answer.state : ""));
      await loadPending();
    }
    if (p.status === "sealed") acts.appendChild(button("批准", "primary", () => act("approve")));
    acts.appendChild(button("拒绝", "", () => {
      if (!reason.value.trim()) { reason.focus(); throw new Error("拒绝要写理由"); }
      return act("reject");
    }));
    if (p.status === "sealed") {
      acts.appendChild(button("修改…", "ghost", async () => {
        if (edit.hidden) { edit.hidden = false; edit.focus(); return; }
        await act("modify", { patch: edit.value });
      }));
    }
    c.appendChild(reason);
    c.appendChild(edit);
    c.appendChild(acts);
    return c;
  }

  // ---- pending: handoffs and decision sheet items ----------------------------------------------
  function handoffCard(h) {
    const c = el("article", null, "card" + (h.approval === "stale" ? " stale" : ""));
    const hd = el("header");
    hd.appendChild(el("span", h.id, "id"));
    hd.appendChild(el("span", (h.title || "") + " · " + (h.status || ""), "muted"));
    c.appendChild(hd);
    const dl = el("dl");
    facts(dl, [["文件夹", h.dir + "/HANDOFF.md（在 Obsidian 里读全文）"], ["问题", (h.problems || []).join("；")]]);
    c.appendChild(dl);
    const s = el("p"); s.appendChild(el("span", "你批的是正文 sha256 ")); s.appendChild(el("span", h.sha, "sha")); c.appendChild(s);
    const reason = el("input"); reason.type = "text"; reason.placeholder = "拒绝的理由（必填）";
    const acts = el("div", null, "actions");
    const act = async (action) => {
      if (action === "reject" && !reason.value.trim()) { reason.focus(); throw new Error("拒绝要写理由"); }
      if (!window.confirm((action === "approve" ? "批准" : "拒绝") + "交接 " + h.id + "？\nsha256 " + h.sha)) return;
      const r = await post("/api/round/handoff", { dir: h.dir, action, expect_sha: h.sha, reason: reason.value || undefined });
      status(h.id + "：" + r.state);
      await loadPending();
    };
    acts.appendChild(button("批准交接", "primary", () => act("approve")));
    acts.appendChild(button("拒绝", "", () => act("reject")));
    c.appendChild(reason);
    c.appendChild(acts);
    c.appendChild(notesBlock(h));
    return c;
  }
  // ---- developer notes on a sealed handoff (docs/REVIEW-NOTES.md): a new Markdown file, the handoff is not touched ----
  let allNotes = [];
  function notesBlock(h) {
    const box = el("div", null, "notes");
    box.appendChild(el("strong", "批注"));
    const mine = allNotes.filter((n) => n.lane + "/" + n.checkpoint === h.dir);
    mine.forEach((n) => {
      const d = el("div", null, "note" + (n.current && !n.withdrawn ? "" : " old"));
      d.appendChild(el("span", n.author + " · " + n.at + (n.current ? "" : " · 写在旧版本上") +
        (n.withdrawn ? " · 已撤回，不要照它做" + (n.replaced_by ? "（改为 " + n.replaced_by + "）" : "") : ""), "src"));
      d.appendChild(document.createTextNode(n.text));
      box.appendChild(d);
    });
    if (!mine.length) box.appendChild(el("p", "还没有批注。", "muted"));
    const ta = el("textarea"); ta.placeholder = "写一条批注：下一步会读到它（不改交接本身）";
    const acts = el("div", null, "actions");
    acts.appendChild(button("保存批注", "ghost", async () => {
      if (!ta.value.trim()) { ta.focus(); throw new Error("批注不能是空的"); }
      const r = await post("/api/round/note", { dir: h.dir, expect_sha: h.sha, text: ta.value });
      status("批注已保存：" + r.id);
      await loadPending();
    }));
    box.appendChild(ta); box.appendChild(acts);
    return box;
  }
  async function loadLedger() {
    const d = await get("/api/round/ledger");
    $("ledger-counts").textContent = "待决 " + d.counts.open + " · 已决 " + d.counts.decided;
    const tb = $("ledger").querySelector("tbody");
    tb.textContent = "";
    const kinds = { decision: "决策单", handoff: "交接", proposal: "AGENTS 提议" };
    d.entries.forEach((e) => {
      const tr = el("tr", null, e.state);
      const c1 = el("td"); c1.appendChild(el("strong", e.id)); c1.appendChild(el("div", kinds[e.kind] + " · " + (e.title || ""), "muted"));
      c1.appendChild(el("div", e.state === "open" ? "还没决定" : "已决：" + (e.decision || "-"), "muted")); tr.appendChild(c1);
      const c2 = el("td"); c2.appendChild(el("div", e.evidence.path || "-")); c2.appendChild(el("span", (e.evidence.sha256 || "-").slice(0, 16), "sha")); tr.appendChild(c2);
      const c3 = el("td"); c3.appendChild(el("span", e.version.sha256 ? e.version.sha256.slice(0, 16) : "-", "sha")); c3.appendChild(el("div", e.version.what, "muted")); tr.appendChild(c3);
      const b = e.decided_by;
      const c4 = el("td");
      c4.appendChild(el("div", b ? ({ owner: "owner 本人", mastermind: "mastermind 代答" }[b.by] || b.by) + (b.via ? " · via " + b.via : "") : "-"));
      if (b && b.quote) c4.appendChild(el("div", "owner 原话：" + b.quote, "muted"));
      if (b && b.at) c4.appendChild(el("div", b.at, "muted"));
      tr.appendChild(c4);
      const c5 = el("td"); c5.appendChild(el("div", e.default.text));
      c5.appendChild(el("div", e.state === "open" ? "还没按默认执行" : (e.default.applied ? "已按默认执行" : "没有按默认"), "muted")); tr.appendChild(c5);
      tb.appendChild(tr);
    });
  }
  async function loadBoss() {
    const b = await get("/api/round/boss");
    const tb = $("boss").querySelector("tbody");
    tb.textContent = "";
    b.lanes.forEach((l) => {
      const tr = el("tr");
      const c1 = el("td"); c1.appendChild(el("strong", l.lane)); if (l.goal) c1.appendChild(el("div", l.goal, "muted")); tr.appendChild(c1);
      const c2 = el("td");
      c2.appendChild(el("span", { done: "做完了", working: "还在做", "waiting for you": "等你", "no handoff yet": "还没交接", unknown: "读不出来" }[l.state] || l.state,
        "st " + (l.state === "waiting for you" ? "waiting" : l.state)));
      if (l.items) c2.appendChild(el("div", l.items.done + " / " + l.items.total + " 条（" + l.checkpoint + "）", "muted"));
      tr.appendChild(c2);
      const c3 = el("td");
      c3.appendChild(el("span", { yes: "能", "not yet": "还不能", "already accepted": "已验收", unknown: "不知道" }[l.accept.state] || l.accept.state,
        "st " + (l.accept.state === "yes" ? "yes" : "")));
      c3.appendChild(el("div", l.accept.reason, "muted"));
      tr.appendChild(c3);
      const c4 = el("td");
      if (!l.todo.length) c4.appendChild(el("span", "不用你做什么", "muted"));
      l.todo.slice(0, 1).forEach((t) => {
        c4.appendChild(el("div", t.text));
        if (t.kind === "dialog") {  // the owner answers it; the page names the command and presses nothing
          c4.appendChild(el("div", "你运行：", "muted"));
          c4.appendChild(el("code", t.command));
          return;
        }
        c4.appendChild(button("去处理" + (l.todo.length > 1 ? "（共 " + l.todo.length + " 件）" : ""), "primary", () => {
          const card = document.querySelector('[data-key="' + t.kind + ":" + (t.dir || t.id) + '"]');
          (card || $("h-pending")).scrollIntoView({ behavior: "smooth", block: "start" });
        }));
      });
      if (l.notes) c4.appendChild(el("div", l.notes + " 条批注，" + l.notes_open + " 条还没处理", "muted"));
      tr.appendChild(c4);
      tb.appendChild(tr);
    });
    if (b.round_notes_open) {
      const tr = el("tr"), td = el("td", "整轮批注 " + b.round_notes_open + " 条还没处理（pai agents notes draft <轮次文件夹> _round）", "muted");
      td.colSpan = 4;
      tr.appendChild(td);
      tb.appendChild(tr);
    }
  }
  function decisionCard(d) {
    const c = el("article", null, "card");
    const hd = el("header");
    hd.appendChild(el("span", d.id, "id"));
    hd.appendChild(el("strong", d.title));
    c.appendChild(hd);
    if (d.text) c.appendChild(el("p", d.text));
    const f = d.fields || {};
    const dl = el("dl");
    facts(dl, [["选项", f.options], ["取舍", f.tradeoffs], ["推荐", f.recommendation], ["默认", f.default], ["阻塞", f.blocks],
      ["决策单", d.sheet]]);
    c.appendChild(dl);
    const s = el("p"); s.appendChild(el("span", "这一项的 sha ")); s.appendChild(el("span", d.sha.slice(0, 12), "sha")); c.appendChild(s);
    const choice = el("input"); choice.type = "text"; choice.placeholder = "你的选择，例如 A（必填）";
    const note = el("input"); note.type = "text"; note.placeholder = "备注（可选）";
    const acts = el("div", null, "actions");
    acts.appendChild(button("回答", "primary", async () => {
      if (!choice.value.trim()) { choice.focus(); throw new Error("先写你的选择"); }
      const r = await post("/api/round/answer", { sheet: d.sheet, id: d.id, sha: d.sha, choice: choice.value.trim(), note: note.value || undefined });
      status(d.id + "：" + r.state);
      await loadPending();
    }));
    c.appendChild(choice); c.appendChild(note); c.appendChild(acts);
    return c;
  }

  async function loadPending() {
    const d = await get("/api/round/decisions");
    $("round-name").textContent = d.round;
    $("counts").textContent = "提议 " + d.counts.proposal + " · 交接 " + d.counts.handoff + " · 决策 " + d.counts.decision;
    const items = d.pending || [];
    const sheetFor = {};
    items.filter((x) => x.kind === "decision" && x.proposal).forEach((x) => { sheetFor[x.proposal] = x; });
    allNotes = ((await get("/api/round/notes")).notes) || [];
    const fill = (id, list, make) => { const box = $(id); box.textContent = ""; list.forEach((x) => { const c = make(x); c.dataset.key = x.kind + ":" + (x.dir || x.id); box.appendChild(c); }); if (!list.length) box.appendChild(el("p", "无", "muted")); };
    fill("proposals", items.filter((x) => x.kind === "proposal"), (p) => proposalCard(p, sheetFor[p.id]));
    fill("handoffs", items.filter((x) => x.kind === "handoff"), handoffCard);
    fill("decisions", items.filter((x) => x.kind === "decision" && !x.proposal), decisionCard);
    $("none").hidden = items.length > 0;
    const un = d.unsealed_proposals || [];
    $("unsealed-box").hidden = !un.length;
    $("unsealed").textContent = "";
    un.forEach((u) => $("unsealed").appendChild(el("li", (u.id || "?") + " · " + u.file + " · " + u.why)));
    await loadBoss();
    await loadLedger();
  }

  // ---- the rules panel -------------------------------------------------------------------------
  async function loadRules() {
    const wt = $("wt").value;
    if (!wt) return;
    const agent = $("agent").value;
    const d = await get("/api/rules/effective?wt=" + encodeURIComponent(wt) + (agent ? "&agent=" + agent : ""));
    const tb = $("files").querySelector("tbody");
    tb.textContent = "";
    ((d.loader || {}).files || []).forEach((f) => {
      const tr = el("tr");
      [f.path, f.role || "-", f.loaded ? "是" : "否", (f.how || "-") + (f.via ? "（" + f.via + "）" : ""), (f.evidence || "") + (f.why ? "；" + f.why : "")]
        .forEach((v, i) => tr.appendChild(el("td", v, !f.loaded && i === 0 ? "unloaded" : "")));
      tb.appendChild(tr);
    });
    $("warnings").textContent = "";
    ((d.loader || {}).warnings || []).forEach((w) => $("warnings").appendChild(el("li", w.code + "：" + w.message, w.level === "red" ? "red" : "")));
    const st = d.staleness;
    $("stale").hidden = !(st && st.stale);
    $("stale").textContent = st && st.stale ? "L0 或 lane 定义变了，这条 lane 的 L2 已过期：pai round l2 " + (d.lane || "LANE") + " --write" : "";
    const rules = d.rules || [];
    $("rules-empty").hidden = rules.length > 0;
    const c = d.counts || {};
    $("rule-counts").textContent = "L0 " + (c.L0 || 0) + " · L1 " + (c.L1 || 0) + " · L2 " + (c.L2 || 0);
    const box = $("rules");
    box.textContent = "";
    const bySection = {};
    rules.forEach((r) => { (bySection[r.section || "（无标题）"] = bySection[r.section || "（无标题）"] || []).push(r); });
    Object.keys(bySection).forEach((sec) => {
      box.appendChild(el("h4", sec));
      bySection[sec].forEach((r) => {
        const row = el("div", null, "rule " + r.layer);
        row.appendChild(el("span", null, "bar"));
        const body = el("div");
        body.appendChild(el("div", r.text));
        const s = r.source || {};
        body.appendChild(el("div", r.layer + " · " + r.origin + " · " + s.file + ":" + s.line + (r.applies && r.applies !== "always" ? " · " + r.applies : "") +
          ((r.flags || []).length ? " · " + r.flags.join(", ") : ""), "src"));
        row.appendChild(body);
        box.appendChild(row);
      });
    });
    $("conflicts").textContent = "";
    (d.conflicts || []).forEach((x) => $("conflicts").appendChild(el("li", x.kind + "：" + (x.rules || []).join(", ") + " ↔ " + x.with + "（" + x.note + "）")));
    if (!(d.conflicts || []).length) $("conflicts").appendChild(el("li", "无", "muted"));
  }

  async function start() {
    try {
      const s = await api("GET", "/api/session");
      csrf = s.csrf;
      const wts = await api("GET", "/api/wt/list");
      const sel = $("wt");
      sel.textContent = "";
      (wts.worktrees || []).forEach((w) => { const o = el("option", w.label || w.path); o.value = w.path; sel.appendChild(o); });
      if (qs.get("wt")) sel.value = qs.get("wt");
      sel.addEventListener("change", () => loadRules().catch((e) => show(String(e.message || e))));
      $("agent").addEventListener("change", () => loadRules().catch((e) => show(String(e.message || e))));
      $("reload").addEventListener("click", () => { show(""); loadPending().catch((e) => show(String(e.message || e))); });
      await Promise.all([loadPending(), loadRules()]);
      show("");
    } catch (e) { show(String(e.message || e)); }
  }
  start();
})();
