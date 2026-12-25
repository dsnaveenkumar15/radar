"use strict";
/* The first page: dots on the round radar, and strips that follow the version the visitor picks. The numbers for every
   version come from the server (web/radar_board.py); this file only shows them. Choices stay in this browser. */
(function () {
  function spot(changes, angle) {
    // Closer to the centre means more can break. The scale is logarithmic: 1 change and 400 changes both stay readable.
    const reach = changes ? Math.max(0.13, 0.6 - 0.083 * Math.log(changes)) : 0.85, a = angle * Math.PI / 180;
    return {left: 50 + 48.6 * reach * Math.sin(a), top: 50 - 48.6 * reach * Math.cos(a), labelLeft: (Math.sin(a) > 0) === (reach > 0.5)};
  }
  function verdict(row, at) {
    const changes = row.changes[at], advisories = row.advisories[at], current = at === row.versions.length - 1;
    return {kind: changes ? "break" : advisories ? "alert" : "clear",
            text: changes ? changes + " breaking" : advisories ? "" : current ? "Up to date" : "Nothing breaks",
            security: advisories ? advisories + " security" : "",
            why: changes ? "These matter only if your code uses the names." : current ? "You have the latest version."
              : "No name or parameter was removed since " + row.versions[at] + ".",
            examples: row.examples.filter(function (e) { return e.at > at; })};
  }
  if (typeof module !== "undefined" && module.exports) module.exports = {spot: spot, verdict: verdict};
  if (typeof document === "undefined") return;

  const rows = JSON.parse(document.getElementById("board-data").textContent), byKey = {};
  const scope = document.getElementById("scope"), note = document.getElementById("board-note"), remember = document.getElementById("remember");
  const example = note.textContent;
  let mine = null, onlyMine = false, open = null;

  function read(key) { try { return JSON.parse(localStorage.getItem(key)); } catch (e) { return null; } }
  function write(key, value) { try { if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* blocked storage */ } }

  rows.forEach(function (row, i) {
    byKey[row.key] = row;
    row.strip = document.querySelector('.strip[data-key="' + CSS.escape(row.key) + '"]');
    row.angle = (195 + i * 137.5) % 360;                    // golden angle: neighbours in the list are far apart on the radar
    row.dot = document.createElement("button");
    row.dot.type = "button";
    row.dot.tabIndex = -1;                                  // the strips are the keyboard way; the radar is decoration
    row.dot.append(document.createElement("i"), document.createElement("span"));
    row.dot.lastChild.textContent = row.name + (row.language === "JavaScript" ? " JS" : "");
    row.dot.style.setProperty("--turn", (row.angle / 360 - 1).toFixed(3));
    row.dot.addEventListener("click", function () {
      toggle(row, true);
      row.strip.scrollIntoView({block: "nearest", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth"});
    });
    scope.append(row.dot);
    row.strip.querySelector("select").addEventListener("change", function (event) {
      row.at = row.versions.indexOf(event.target.value);
      show(row);
      arrange();
      event.target.focus({preventScroll: true});
      save();
    });
    row.strip.querySelector(".more-toggle").addEventListener("click", function () { toggle(row, open !== row); });
    if (!row.strip.querySelector(".strip-more").hidden) open = row;
  });

  function toggle(row, wanted) {
    open = wanted ? row : null;
    for (const r of rows) {
      const on = r === open;
      r.strip.querySelector(".strip-more").hidden = !on;
      r.strip.querySelector(".more-toggle").setAttribute("aria-expanded", String(on));
      r.dot.classList.toggle("on", on);
    }
  }

  function show(row) {
    const v = verdict(row, row.at), s = row.strip, place = spot(row.changes[row.at], row.angle);
    s.className = "strip " + v.kind;
    s.querySelector("select").value = row.versions[row.at];
    s.querySelector(".verdict b").textContent = v.text;
    s.querySelector(".verdict .sec").textContent = v.security;
    s.querySelector(".why").textContent = v.why;
    s.querySelector(".examples").replaceChildren(...v.examples.map(function (e) {
      const li = document.createElement("li"), b = document.createElement("b");
      b.textContent = e.name;
      li.append(b, ": " + e.detail + " in " + e.version);
      return li;
    }));
    s.querySelector(".worst").hidden = !v.security;
    s.querySelector(".worst span").textContent = row.worst[row.at];
    for (const a of s.querySelectorAll("h3 a, a.all")) a.search = "?from=" + encodeURIComponent(row.versions[row.at]);
    row.dot.className = "dot " + v.kind + (place.labelLeft ? " flip" : "") + (row === open ? " on" : "");
    row.dot.style.setProperty("left", place.left + "%");
    row.dot.style.setProperty("top", place.top + "%");
  }

  function arrange() {
    const order = rows.slice().sort(function (a, b) {
      return b.changes[b.at] - a.changes[a.at] || b.advisories[b.at] - a.advisories[a.at] || (a.name < b.name ? -1 : 1);
    });
    const count = {work: 0, clear: 0};
    for (const row of order) {
      const bay = row.changes[row.at] || row.advisories[row.at] ? "work" : "clear", hidden = onlyMine && mine.indexOf(row.key) < 0;
      document.getElementById("bay-" + bay).append(row.strip);
      row.strip.hidden = row.dot.hidden = hidden;
      if (!hidden) count[bay] += 1;
    }
    for (const bay of ["work", "clear"]) document.getElementById("n-" + bay).textContent = count[bay];
  }

  function save() {
    if (!remember.checked) return;
    const versions = {};
    for (const row of rows) versions[row.key] = row.versions[row.at];
    write("radar:versions", versions);
  }

  function say(text, label, action) {
    note.textContent = text + " ";
    if (!label) return;
    const b = document.createElement("button");
    b.type = "button";
    b.className = "link";
    b.textContent = label;
    b.addEventListener("click", action);
    note.append(b);
  }

  function describe() {
    if (onlyMine) {
      say("Showing the " + mine.length + (mine.length === 1 ? " library" : " libraries") + " from your file.", "Show all " + rows.length, function () { onlyMine = false; arrange(); describe(); });
    } else if (mine) {
      say("Showing all " + rows.length + " libraries.", "Show only mine", function () { onlyMine = true; arrange(); describe(); });
    } else {
      say(remember.checked ? "These are your versions from last time." : example);
    }
  }

  const saved = read("radar:versions"), list = read("radar:mine");
  for (const row of rows) {
    const at = saved && typeof saved === "object" ? row.versions.indexOf(saved[row.key]) : -1;
    if (at >= 0) row.at = at;
  }
  if (saved && typeof saved === "object") remember.checked = true;
  mine = Array.isArray(list) ? list.filter(function (key) { return byKey[key]; }) : null;
  if (mine && !mine.length) mine = null;
  onlyMine = Boolean(mine);
  document.getElementById("remember-box").hidden = false;
  remember.addEventListener("change", function () {
    if (remember.checked) { save(); return; }
    write("radar:versions", null);
    write("radar:mine", null);
    mine = null;
    onlyMine = false;
    arrange();
    describe();
  });
  rows.forEach(show);
  arrange();
  if (mine) toggle(byKey[mine.slice().sort(function (a, b) { return byKey[b].changes[byKey[b].at] - byKey[a].changes[byKey[a].at]; })[0]], true);
  else toggle(open, Boolean(open));
  describe();
})();
