"use strict";
/* The digest filter: only news about the libraries in the visitor's own file, or, without a file, the ones Radar follows. */
(function () {
  function wantedTags(libTags, mine) {
    const keys = Array.isArray(mine) ? mine.filter(function (k) { return libTags[k]; }) : [];
    const from = keys.length ? keys : Object.keys(libTags);
    return {tags: Array.from(new Set(from.map(function (k) { return libTags[k]; }))), own: keys.length};
  }
  function matches(affects, tags) { return affects.some(function (tag) { return tags.indexOf(tag) >= 0; }); }

  if (typeof module !== "undefined" && module.exports) module.exports = {wantedTags: wantedTags, matches: matches};
  if (typeof document === "undefined") return;

  function read(key) { try { return JSON.parse(localStorage.getItem(key)); } catch (e) { return null; } }   // blocked storage: no list
  const wanted = wantedTags(JSON.parse(document.getElementById("lib-tags").textContent), read("radar:mine"));
  const box = document.getElementById("only"), items = Array.from(document.querySelectorAll("[data-affects]"));
  if (!wanted.tags.length || !items.length) return;
  document.getElementById("only-label").textContent = wanted.own
    ? "Only news about my libraries (" + wanted.own + ")" : "Only news about the libraries Radar follows";
  document.getElementById("only-choose").hidden = Boolean(wanted.own);
  document.getElementById("only-box").hidden = false;
  const small = document.getElementById("n-small"), none = document.getElementById("top-none");

  box.addEventListener("change", function () {
    let top = 0, rest = 0;
    for (const item of items) {
      item.hidden = box.checked && !matches(item.dataset.affects.split(" ").filter(Boolean), wanted.tags);
      if (!item.hidden) { if (item.tagName === "ARTICLE") top += 1; else rest += 1; }
    }
    if (small) small.textContent = rest;
    none.hidden = top > 0;
  });
})();
