"use strict";
/* One click on a sample fills its fields and says what to expect. It never starts the check: the visitor does. */
(function () {
  for (const box of document.querySelectorAll(".samples")) {
    const note = box.querySelector(".samples-note"), buttons = box.querySelectorAll("button[data-fill]");
    const mark = function (chosen, text) {
      for (const b of buttons) b.setAttribute("aria-pressed", String(b === chosen));
      note.textContent = text;
    };
    let form = null;
    for (const button of buttons) {
      const fill = JSON.parse(button.dataset.fill);
      button.addEventListener("click", function () {
        for (const id of Object.keys(fill)) {
          const field = document.getElementById(id), details = field.closest("details");
          field.value = fill[id];
          field.dispatchEvent(new Event("change", {bubbles: true}));
          if (details) details.open = Object.keys(fill).some(function (k) { return fill[k] && details.contains(document.getElementById(k)); });
        }
        const old = document.getElementById(box.dataset.clears);
        if (old) old.replaceChildren();              // an earlier result does not belong to this sample
        const go = form.querySelector("button:not([type=button])");
        mark(button, button.dataset.expect + (go.disabled ? " Live runs are paused now." : " Now press \"" + go.textContent.trim() + "\"."));
      });
      form = form || document.getElementById(Object.keys(fill)[0]).form;
    }
    if (form) form.addEventListener("input", function () { mark(null, ""); });     // edited by hand: the note is no longer true
  }
})();
