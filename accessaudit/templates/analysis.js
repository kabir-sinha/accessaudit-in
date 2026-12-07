/* analysis.html only (V2): sector tabs. Without this script every sector is a visible sub-section with its own
   heading, so nothing is lost with JavaScript off. With it, each table's sectors become tabs (WAI-ARIA tabs pattern:
   Left/Right arrows, Home, End; only the selected tab is in the Tab order). Printing shows every panel (CSS). */
(function () {
  "use strict";
  var doc = document;
  doc.querySelectorAll("[data-tabs]").forEach(function (box) {
    var list = box.querySelector('[role="tablist"]');
    var tabs = Array.prototype.slice.call(list.querySelectorAll('[role="tab"]'));
    var panels = tabs.map(function (t) { return doc.getElementById(t.getAttribute("aria-controls")); });
    list.hidden = false;
    panels.forEach(function (p, i) {
      p.setAttribute("role", "tabpanel");
      p.setAttribute("aria-labelledby", tabs[i].id);         // named by its tab, as the pattern expects
      var h = p.querySelector(".panel-heading");
      if (h) { h.classList.add("visually-hidden"); }          // still read in the outline, not shown twice
    });
    function select(i, focus) {
      tabs.forEach(function (t, k) {
        var on = k === i;
        t.setAttribute("aria-selected", on ? "true" : "false");
        t.tabIndex = on ? 0 : -1;
        panels[k].hidden = !on;
      });
      if (focus) { tabs[i].focus(); }
    }
    tabs.forEach(function (t, i) {
      t.addEventListener("click", function () { select(i, false); });
      t.addEventListener("keydown", function (e) {
        var n = tabs.length, j = null;
        if (e.key === "ArrowRight") { j = (i + 1) % n; }
        else if (e.key === "ArrowLeft") { j = (i - 1 + n) % n; }
        else if (e.key === "Home") { j = 0; }
        else if (e.key === "End") { j = n - 1; }
        if (j !== null) { e.preventDefault(); select(j, true); }
      });
    });
    select(0, false);
  });
})();
