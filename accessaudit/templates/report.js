/* AccessAudit-IN report enhancements. Progressive: with JavaScript off every finding is still
   in the page and the controls below simply stay hidden. No network access, no tracking. */
(function () {
  "use strict";
  var doc = document, root = doc.documentElement;

  // A polite live region for short confirmations ("Copied").
  var live = doc.createElement("div");
  live.className = "visually-hidden";
  live.setAttribute("role", "status");
  doc.body.appendChild(live);
  function say(msg) { live.textContent = ""; setTimeout(function () { live.textContent = msg; }, 50); }

  doc.querySelectorAll("[data-enhance]").forEach(function (el) { el.hidden = false; });

  // ---- theme switch: auto (follow the OS) / light / dark, remembered on this device
  function store(key, val) { try { if (val) localStorage.setItem(key, val); else localStorage.removeItem(key); } catch (e) { /* private mode */ } }
  var current = root.getAttribute("data-theme") || "auto";
  doc.querySelectorAll('input[name="aa-theme"]').forEach(function (r) {
    r.checked = r.value === current;
    r.addEventListener("change", function () {
      if (r.value === "auto") root.removeAttribute("data-theme"); else root.setAttribute("data-theme", r.value);
      store("aa-theme", r.value === "auto" ? null : r.value);
    });
  });

  // ---- print: open every disclosure so the printout / PDF contains all evidence
  var reopen = [];
  window.addEventListener("beforeprint", function () {
    reopen = [];
    doc.querySelectorAll("details:not([open])").forEach(function (d) { d.open = true; reopen.push(d); });
  });
  window.addEventListener("afterprint", function () { reopen.forEach(function (d) { d.open = false; }); reopen = []; });
  doc.querySelectorAll('[data-action="print"]').forEach(function (b) { b.addEventListener("click", function () { window.print(); }); });

  // ---- findings filter (per site): outcome checkboxes, expand/collapse all, live count
  doc.querySelectorAll("[data-filter]").forEach(function (bar) {
    var list = bar.nextElementSibling;
    if (!list) return;
    var items = Array.prototype.slice.call(list.querySelectorAll("details.finding"));
    var boxes = Array.prototype.slice.call(bar.querySelectorAll('input[type="checkbox"]'));
    var status = bar.querySelector(".fstatus");
    function apply() {
      var on = {};
      boxes.forEach(function (b) { on[b.value] = b.checked; });
      var shown = 0;
      items.forEach(function (d) { var vis = on[d.getAttribute("data-outcome")] !== false; d.hidden = !vis; if (vis) shown++; });
      status.textContent = "Showing " + shown + " of " + items.length + " rule" + (items.length === 1 ? "" : "s") + ".";
    }
    boxes.forEach(function (b) { b.addEventListener("change", apply); });
    bar.querySelectorAll("[data-action]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var open = btn.getAttribute("data-action") === "expand";
        items.forEach(function (d) { if (!d.hidden) d.open = open; });
        say(open ? "All shown rules expanded." : "All rules collapsed.");
      });
    });
    apply();
  });

  // ---- copy buttons (selector / fix code)
  function fallbackCopy(text) {
    var t = doc.createElement("textarea");
    t.value = text; t.setAttribute("readonly", ""); t.style.position = "fixed"; t.style.opacity = "0";
    doc.body.appendChild(t); t.select();
    var ok = false;
    try { ok = doc.execCommand("copy"); } catch (e) { ok = false; }
    doc.body.removeChild(t);
    return ok;
  }
  doc.querySelectorAll("button.copy").forEach(function (btn) {
    var label = btn.firstChild;  // the visible "Copy" text node
    btn.addEventListener("click", function () {
      var text = btn.getAttribute("data-copy") || "";
      function done(ok) {
        label.nodeValue = ok ? "Copied" : "Copy failed";
        say(ok ? "Copied to clipboard." : "Could not copy. Select the text and copy it manually.");
        setTimeout(function () { label.nodeValue = "Copy"; }, 1800);
      }
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(function () { done(true); }, function () { done(fallbackCopy(text)); });
      } else { done(fallbackCopy(text)); }
    });
  });

  // ---- contents: mark the section currently in view
  var links = {};
  doc.querySelectorAll(".toc a[href^='#']").forEach(function (a) { links[a.getAttribute("href").slice(1)] = a; });
  if ("IntersectionObserver" in window) {
    var visible = {};
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) { visible[e.target.id] = e.isIntersecting; });
      var first = null;
      Object.keys(links).forEach(function (id) { if (!first && visible[id]) first = id; });
      if (!first) return;
      Object.keys(links).forEach(function (id) {
        if (id === first) links[id].setAttribute("aria-current", "true"); else links[id].removeAttribute("aria-current");
      });
    }, { rootMargin: "0px 0px -60% 0px" });
    Object.keys(links).forEach(function (id) { var el = doc.getElementById(id); if (el) io.observe(el); });
  }
})();
