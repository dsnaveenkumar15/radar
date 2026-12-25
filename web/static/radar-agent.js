"use strict";
(function () {
  // The plan's reasons often begin with the candidate id already ("C1 · ..."); show the id once.
  function planLabel(id, reason) {
    const text = String(reason || "").trim();
    const lead = text.slice(0, id.length).toLowerCase() === id.toLowerCase() ? text.slice(id.length) : null;
    if (lead === null || /^[a-z0-9_]/i.test(lead)) return text ? id + " · " + text : id;
    const rest = lead.replace(/^[\s·:\-\u2013\u2014]+/, "");
    return rest ? id + " · " + rest : id;
  }

  if (typeof module !== "undefined" && module.exports) module.exports = {planLabel: planLabel};
  if (typeof document === "undefined") return;

  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };

  const form = document.getElementById("agent-form");
  if (form) {
    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const err = document.getElementById("agent-error");
      err.hidden = true;
      const body = {repo_url: document.getElementById("repo-url").value.trim()};
      const r = await fetch("/api/agent/runs", {method: "POST", headers: {"content-type": "application/json"}, body: JSON.stringify(body)});
      const data = await r.json().catch(() => ({}));
      if (!r.ok) {
        err.textContent = typeof data.detail === "string" ? data.detail
          : "The run could not start. Check the address and try again.";
        err.hidden = false;
        return;
      }
      location.href = "/agent/runs/" + data.id;
    });
  }

  const root = document.getElementById("agent-run");
  if (!root) return;
  const runId = root.dataset.run, started = performance.now();
  const board = document.getElementById("agent-board"), trace = document.getElementById("agent-trace");
  const results = document.getElementById("agent-results"), top = document.getElementById("agent-top");
  const cards = {}, spent = {};
  const live = root.dataset.status === "running" || root.dataset.status === "queued";
  const setTop = (k, v) => { top.querySelector(`[data-k="${k}"]`).textContent = v; };
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  const tick = setInterval(() => setTop("time", Math.round((performance.now() - started) / 1000) + " s"), 1000);

  function apply(e) {
    const p = e.payload || {};
    if (e.type === "node") {
      const n = document.querySelector(`#agent-map [data-node="${p.name}"]`);
      if (n) {
        n.classList.toggle("is-active", p.status === "start");
        if (p.status === "end") {
          n.classList.add("is-done");
          spent[p.name] = (spent[p.name] || 0) + (p.ms || 0);                 // investigate runs once per candidate
          n.querySelector("small").textContent = spent[p.name] >= 1000 ? Math.round(spent[p.name] / 1000) + " s" : "under 1 s";
        }
      }
    } else if (e.type === "info") {
      trace.appendChild(el("li", "trace-info", p.text));
    } else if (e.type === "plan") {
      const li = el("li", "trace-plan", "Plan: ");
      p.order.forEach((o) => li.appendChild(el("span", "chip", planLabel(o.id, o.reason))));
      trace.appendChild(li);
    } else if (e.type === "candidate") {
      let c = cards[p.id];
      if (!c) {
        c = cards[p.id] = el("div", "agent-card");
        c.appendChild(el("code", null, p.symbol || p.id));
        c.appendChild(el("span", "card-where", p.path ? p.path + ":" + p.line : ""));
        c.appendChild(el("span", "card-status"));
        board.appendChild(c);
      }
      c.dataset.status = p.status;
      c.querySelector(".card-status").textContent = p.status + (p.reason ? " · " + p.reason : "");
    } else if (e.type === "tool") {
      const li = el("li", "trace-tool"), d = el("details");
      const line = el("summary", null, `${p.candidate} → ${p.name}(${JSON.stringify(p.args)})`);
      if (p.via === "mcp") line.append(" ", el("span", "chip", "called over MCP"));
      d.appendChild(line);
      d.appendChild(el("pre", null, p.result));
      li.appendChild(d);
      trace.appendChild(li);
    } else if (e.type === "verify") {
      trace.appendChild(el("li", p.ok ? "trace-ok" : "trace-bad", `${p.id}: ${p.ok ? "verified against your code" : "dropped: " + p.note}`));
    } else if (e.type === "usage") {
      setTop("tokens", p.total_tokens + " tokens");
      setTop("cost", "$" + p.total_usd.toFixed(4));
    } else if (e.type === "result") {
      renderResult(p);
    } else if (e.type === "error") {
      results.appendChild(el("p", "notice", p.text));
    }
  }

  function diffBlock(text) {
    const pre = el("pre", "diff");
    for (const line of String(text).split("\n")) {
      if (/^(--- |\+\+\+ )/.test(line)) { if (line[0] === "+") pre.appendChild(el("span", "file", line.slice(6))); continue; }
      if (/^@@/.test(line)) { pre.appendChild(el("span", "gap", "\u2026")); continue; }
      pre.appendChild(el("span", line[0] === "+" ? "plus" : line[0] === "-" ? "minus" : "", line || " "));
    }
    return pre;
  }

  // `name` in a model's text becomes code; everything stays text, never HTML.
  function prose(text) {
    const p = el("p");
    text.split(/`([^`\n]+)`/).forEach((part, i) => p.append(i % 2 ? el("code", null, part) : part));
    return p;
  }

  function linkButton(text, file, quiet) {
    const a = el("a", quiet ? "btn btn-quiet" : "btn", text);
    a.href = `/agent/runs/${runId}/${file}`;
    return a;
  }

  function renderResult(p) {
    const at = (f) => (f.evidence || [])[0] || {};
    const found = (p.verified || []).slice().sort((a, b) => String(at(a).path).localeCompare(String(at(b).path)) || at(a).line - at(b).line),
           report = p.report || {}, box = el("section", "pan");
    results.replaceChildren(box);
    box.append(el("h2", null, found.length ? `${plural(found.length, "line")} would break` : "No breaking line found"));
    if (found.length) box.append(el("p", "muted", "Code checked each line against the real file."));
    for (const f of found) {
      const ev = at(f), one = el("details");
      one.append(el("summary", null, `${ev.path}, line ${ev.line}`), prose(f.explanation || ""));
      box.append(one, el("pre", null, ev.quote || ""));
    }
    if (report.summary) box.append(el("h3", null, "What to do"), prose(report.summary));
    if (report.patch) {
      box.append(el("h3", null, "Suggested change"), el("p", "muted", "A model wrote this change. Read it before you apply it."), diffBlock(report.patch));
    }
    const buttons = el("p", "row");
    if (report.patch) buttons.append(linkButton("Download the patch", "patch.diff", false));
    buttons.append(linkButton("Download the issue text", "issue.md", true));
    box.append(buttons);
    for (const path of p.paths || []) {
      const lib = el("section", "pan"), rank = {critical: 0, high: 1, medium: 2, low: 3};
      lib.append(el("h2", null, `${path.package.split(":").pop()} ${path.used} to ${path.latest}`),
                 el("p", null, `Difficulty: ${path.difficulty}, about ${path.effort_hours} hours.` + (path.safe_now ? ` You can go to ${path.safe_now} now without a change.` : "")));
      const advisories = (path.security || []).slice().sort((a, b) => (rank[a.severity] ?? 4) - (rank[b.severity] ?? 4));
      if (advisories.length) {
        const ul = el("ul", "changes"), list = el("details");
        for (const a of advisories) { const li = el("li"); li.append(el("b", "sec", a.severity), `: ${a.summary} (${a.id})`); ul.append(li); }
        list.append(el("summary", null, `${plural(advisories.length, "security problem")} in ${path.used}`), ul);
        lib.append(list);
      }
      results.append(lib);
    }
    const notes = [p.budget_note ? p.budget_note + "." : "", ...(p.notes || []), (p.untracked || []).length ? "Not covered, because Radar does not follow them: " + p.untracked.join(", ") : ""].filter(Boolean);
    if (notes.length) { const box2 = el("section", "pan"); box2.append(el("h2", null, "Good to know"), ...notes.map((n) => el("p", null, n))); results.append(box2); }
    clearInterval(tick);
  }

  if (live) {
    const es = new EventSource(`/api/agent/runs/${runId}/events`);
    es.onmessage = (m) => apply(JSON.parse(m.data));
    es.addEventListener("end", () => { es.close(); clearInterval(tick); });
  } else {
    clearInterval(tick);
    fetch(`/api/agent/runs/${runId}/all`).then((r) => r.json()).then(async (all) => {
      results.replaceChildren();
      for (const e of all) if (e.type === "result" || e.type === "error") apply(e);       // the answer first, then the steps play
      const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
      for (const e of all) {
        if (e.type === "result" || e.type === "error") continue;
        apply(e);
        if (!still && e.type === "node") await new Promise((done) => setTimeout(done, 250));
      }
    }).catch(() => results.replaceChildren(el("p", "notice", "The result could not be loaded. Reload the page to try again.")));
  }
})();
