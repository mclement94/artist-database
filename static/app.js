// Saving goes to Google and takes a few seconds: stop double clicks (which would save twice)
// and show that something is happening.
document.addEventListener("submit", function (e) {
  if (e.defaultPrevented) return;  // e.g. a "Delete?" confirm that was cancelled
  var form = e.target;
  if ((form.method || "get").toLowerCase() !== "post") return;  // e.g. PDF downloads: page stays
  if (form.dataset.sent) { e.preventDefault(); return; }
  form.dataset.sent = "1";
  form.querySelectorAll('button[type="submit"]').forEach(function (b) {
    b.disabled = true;
    b.textContent = "Working… please wait";
  });
});
// Coming back with the browser's Back button: make the buttons usable again.
window.addEventListener("pageshow", function () {
  document.querySelectorAll("form[data-sent]").forEach(function (f) {
    delete f.dataset.sent;
    f.querySelectorAll('button[type="submit"]').forEach(function (b) { b.disabled = false; });
  });
});
// Typed something and about to leave (closed tab, clicked a link)? Ask first.
var dirty = false;
document.addEventListener("input", function (e) {
  if (e.target.form && (e.target.form.method || "").toLowerCase() === "post") dirty = true;
});
document.addEventListener("submit", function () { dirty = false; });
window.addEventListener("beforeunload", function (e) {
  if (dirty) { e.preventDefault(); e.returnValue = ""; }
});

// PDFs (certificate, box label, print). In the app window they open in Preview; in a browser, in a new tab.
function isPdfUrl(url) {
  return /\/certificate$|\/box-label$|\/print-designer\/pdf$|\/certificates\/pdf$/.test(new URL(url, location.href).pathname);
}
window.openPdf = function (url) {
  url = new URL(url, location.href).href;
  if (!(window.pywebview && window.pywebview.api)) { window.open(url, "_blank"); return; }
  var note = document.createElement("div");
  note.textContent = "Making the PDF… it opens in Preview in a moment.";
  note.style.cssText = "position:fixed;bottom:20px;left:50%;transform:translateX(-50%);background:#222;color:#fff;" +
                       "padding:12px 18px;border-radius:10px;z-index:9999;font:15px system-ui,sans-serif";
  document.body.appendChild(note);
  window.pywebview.api.open_pdf(url).then(function (err) {
    note.remove();
    if (err) alert(err);
  });
};
document.addEventListener("click", function (e) {
  var a = e.target.closest && e.target.closest("a[href]");
  if (a && isPdfUrl(a.href)) { e.preventDefault(); openPdf(a.href); }
});
document.addEventListener("submit", function (e) {
  var form = e.target;
  if ((form.method || "get").toLowerCase() === "get" && isPdfUrl(form.action)) {
    e.preventDefault();
    openPdf(form.action + "?" + new URLSearchParams(new FormData(form)).toString());
  }
}, true);
