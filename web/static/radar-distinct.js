"use strict";
/* One change, counted once: the same rule as radar/distinct.py, for lists the browser gets. Tests compare the two. */
(function () {
  const RENAMED = /^likely renamed to (\S+)$/;

  function split(symbol) {
    const parts = symbol.split(".");
    let at = parts.findIndex(function (p) { return p.charAt(0) !== p.charAt(0).toLowerCase(); });
    if (at < 0) at = parts.length - 1;
    return [parts.slice(0, at).join("."), parts.slice(at).join(".")];
  }
  function nested(a, b) { return a === b || a === "" || b === "" || a.startsWith(b + ".") || b.startsWith(a + "."); }
  function kind(detail) { return detail === "removed from the public API" || RENAMED.test(detail) ? "gone" : detail; }
  function plain(detail) {
    const m = RENAMED.exec(detail);
    return m ? "probably renamed to " + split(m[1])[1] : detail;
  }
  function shown(name) { return name.endsWith(".__init__") ? name.slice(0, -".__init__".length) + "()" : name; }

  function distinct(changes) {
    const groups = new Map(), out = [];
    for (const c of changes) {
      const symbol = String(c.symbol || ""), detail = String(c.detail || "");
      const parts = split(symbol), module = parts[0], key = JSON.stringify([parts[1], kind(detail)]);
      if (!groups.has(key)) groups.set(key, []);
      const same = groups.get(key);
      let found = same.find(function (g) { return nested(g.module, module); });
      if (!found) {
        found = {module: module, row: {name: shown(parts[1]), symbol: symbol, detail: plain(detail), paths: 0}};
        same.push(found);
        out.push(found.row);
      }
      found.row.paths += 1;
      if (module.length < found.module.length) { found.module = module; found.row.symbol = symbol; }
      if (RENAMED.test(detail)) found.row.detail = plain(detail);
    }
    return out;
  }

  function whole(value) { return Number.isInteger(value) && value > 0 ? value : 0; }

  function changeCount(diff) {
    const counts = diff.counts && typeof diff.counts === "object" ? diff.counts : {};
    if (Number.isInteger(counts.changes)) return whole(counts.changes);
    const listed = Array.isArray(diff.breaking) ? diff.breaking.filter(function (c) { return c && typeof c === "object"; }) : [];
    return distinct(listed).length + Math.max(0, whole(counts.breaking) - listed.length);
  }

  const api = {distinct: distinct, changeCount: changeCount};
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else window.radarDistinct = api;
})();
