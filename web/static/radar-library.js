"use strict";
/* Compare again as soon as a version is picked; without this script the button does it. */
(function () {
  const form = document.getElementById("compare-form");
  for (const id of ["from", "to"]) document.getElementById(id).addEventListener("change", function () { form.requestSubmit(); });
})();
