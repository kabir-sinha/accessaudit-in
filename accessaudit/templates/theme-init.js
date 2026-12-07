/* Apply the reader's saved theme before the page paints (no flash). Shared by report and dashboard. */
try { var t = localStorage.getItem("aa-theme"); if (t === "light" || t === "dark") document.documentElement.setAttribute("data-theme", t); } catch (e) { /* storage blocked */ }
