/* Copy the feed or MCP address. External file: the CSP forbids inline scripts. */
(function () {
  document.querySelectorAll("[data-copy]").forEach(function (button) {
    var field = document.getElementById(button.getAttribute("data-copy"));
    var status = document.getElementById(field.id.replace("-url", "-copied"));
    button.addEventListener("click", function () {
      field.select();
      var done = function () { status.textContent = "Copied. Paste it into your " + (field.id === "mcp-url" ? "AI tool." : "reader."); };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(field.value).then(done, function () { document.execCommand("copy"); done(); });
      } else {
        document.execCommand("copy");
        done();
      }
    });
  });
})();
