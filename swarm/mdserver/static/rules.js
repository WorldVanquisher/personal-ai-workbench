"use strict";
// Rules page shell (R7-INB-001). Every value goes into the page as text (textContent), never as HTML.
(function () {
  const $ = (id) => document.getElementById(id);
  function show(err) { const e = $("error"); e.hidden = !err; e.textContent = err || ""; }
  async function get(path) {
    const r = await fetch(path, { credentials: "same-origin" });
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || r.status);
    return d;
  }
  async function load() {
    try {
      const wts = await get("/api/wt/list");
      const sel = $("wt");
      sel.textContent = "";
      (wts.worktrees || []).forEach((w) => { const o = document.createElement("option"); o.value = w.path; o.textContent = w.label || w.path; sel.appendChild(o); });
      if (sel.value) $("effective").textContent = JSON.stringify(await get("/api/rules/effective?wt=" + encodeURIComponent(sel.value)), null, 1);
      sel.onchange = load;
      try { $("inbox").textContent = JSON.stringify(await get("/api/rules/inbox"), null, 1); } catch (e) { $("inbox").textContent = String(e.message || e); }
      show("");
    } catch (e) { show(String(e.message || e)); }
  }
  load();
})();
