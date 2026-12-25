"use strict";
(function () {
  function safeHref(url) {
    try {
      const u = new URL(url);
      return u.protocol === "https:" || u.protocol === "http:" ? u.href : null;
    } catch (e) {
      return null;
    }
  }

  // One group per release, in the order the server sent them (newest first).
  function grouped(sentences) {
    const groups = new Map();
    for (const s of sentences) {
      if (!s.change) continue;
      const key = s.change.package + " " + s.change.version;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(s.change);
    }
    return Array.from(groups.values());
  }

  if (typeof module !== "undefined" && module.exports) module.exports = {safeHref: safeHref, grouped: grouped};
  if (typeof document === "undefined") return;

  function el(tag, text, cls) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }

  function sentence(item) {
    const p = el("p", item.text);
    for (const cite of item.cites) {
      const href = cite.url ? safeHref(cite.url) : null;
      p.append(document.createTextNode(" "));
      if (href) {
        const a = el("a", "[" + cite.title + "]");
        a.href = href;
        a.rel = "nofollow noopener";
        p.append(a);
      } else {
        p.append(el("span", "[" + cite.title + "]", "muted"));
      }
    }
    return p;
  }

  function release(group) {
    const box = el("article", undefined, "item breaking"), ul = el("ul", undefined, "changes"), first = group[0];
    box.append(el("h3", first.package.split(":").pop() + " " + first.version));
    for (const c of group) {
      const li = el("li");
      li.append(el("b", c.name), ": " + c.detail);
      ul.append(li);
    }
    box.append(ul);
    return box;
  }

  function render(out, data) {
    out.replaceChildren();
    const rest = data.sentences.filter(function (s) { return !s.change; });
    const groups = grouped(data.sentences);
    for (const group of groups) out.append(release(group));
    if (rest.length || data.note) {
      const box = el("div", undefined, "pan");
      for (const s of rest) box.append(sentence(s));
      if (data.note) box.append(el("p", data.note, "muted"));
      for (const name of new Set(groups.map(function (g) { return g[0].package; }))) {
        const p = el("p"), a = el("a", "See all changes in " + name.split(":").pop());
        a.href = "/library/" + name.replace(":", "/");
        p.append(a);
        box.append(p);
      }
      out.append(box);
    }
  }

  const form = document.getElementById("ask-form");
  const out = document.getElementById("ask-result");
  if (!form || !out) return;
  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    out.replaceChildren(el("p", "Searching…", "muted"));
    let response;
    try {
      response = await fetch("/api/ask", {
        method: "POST",
        headers: {"content-type": "application/json"},
        body: JSON.stringify({question: form.question.value}),
      });
    } catch (e) {
      out.replaceChildren(el("p", "Could not reach the server."));
      return;
    }
    const data = await response.json().catch(function () { return {}; });
    if (response.status === 429) {
      out.replaceChildren(el("p", "Too many questions. Try again in a minute."));
    } else if (response.status === 503) {
      out.replaceChildren(el("p", "The answering model is busy. Try again in a few seconds."));
    } else if (!response.ok) {
      out.replaceChildren(el("p", typeof data.detail === "string" ? data.detail : "Asking failed (" + response.status + ")"));
    } else {
      render(out, data);
    }
  });

  // A question typed into the search box on this site arrives filled in: ask it. A pasted link only fills the box.
  var sameSite = false;
  try { sameSite = new URL(document.referrer).origin === location.origin; } catch (e) { sameSite = false; }
  if (sameSite && form.question.dataset.fromSite === "1" && form.question.value) form.requestSubmit();
})();
