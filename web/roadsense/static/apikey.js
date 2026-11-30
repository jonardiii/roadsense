/* The detector's API key on the Settings page, kept like a saved password in Apple's Passwords: the page never holds
   it. Show or Copy asks for your password; the server checks it and hands the key back (a few tries at most). It is
   shown for 30 seconds, or copied, and then forgotten again: covered with dots, and gone from the page. */
(function () {
  var row = document.getElementById("api-key");
  if (!row) return;
  var form = row.parentNode.querySelector(".key-unlock"), text = row.querySelector(".key-text");
  var input = form.querySelector("input"), err = form.querySelector(".key-err"), unlock = form.querySelector("[type=submit]");
  var DOTS = text.textContent, key = null, pending = null, timer = 0, SHOW_S = 30;

  function hide() {
    key = null; clearTimeout(timer);
    text.textContent = DOTS; text.classList.remove("shown");
    text.setAttribute("aria-label", "Detector API key, hidden");
    row.querySelector("[data-key=show]").textContent = "Show";
  }
  function act(what) {
    clearTimeout(timer);
    timer = setTimeout(hide, SHOW_S * 1000);          // forgotten again after 30 s, as Apple locks it again
    if (what === "show") {
      text.textContent = key; text.classList.add("shown");
      text.setAttribute("aria-label", "Detector API key");
      row.querySelector("[data-key=show]").textContent = "Hide";
    } else if (what === "copy") {
      var b = row.querySelector("[data-key=copy]");
      var done = function () { b.textContent = "Copied"; setTimeout(function () { b.textContent = "Copy"; }, 1800); };
      if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(key).then(done, function () { act("show"); });
      else act("show");                                 // (no clipboard here: shown instead, to copy by hand)
    }
  }
  function ask(what) {
    pending = what;
    form.hidden = false; err.hidden = true; input.value = "";
    input.focus();
  }
  function closeForm() { form.hidden = true; input.value = ""; pending = null; }

  row.addEventListener("click", function (e) {
    var b = e.target.closest("[data-key]");
    if (!b) return;
    var what = b.getAttribute("data-key");
    if (what === "show" && text.classList.contains("shown")) { hide(); return; }
    if (key) act(what); else ask(what);
  });
  form.addEventListener("click", function (e) { if (e.target.closest("[data-key=cancel]")) closeForm(); });
  form.addEventListener("submit", function (e) {
    e.preventDefault();
    var body = new FormData();
    body.append("csrf_token", row.getAttribute("data-csrf"));
    body.append("password", input.value);
    unlock.disabled = true;
    fetch(row.getAttribute("data-url"), { method: "POST", body: body, credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (!j.ok) { err.textContent = j.error || "Could not check the password."; err.hidden = false; input.select(); return; }
        key = j.key;
        var what = pending; closeForm(); act(what);
      })
      .catch(function () { err.textContent = "Could not reach the website. Try again."; err.hidden = false; })
      .then(function () { unlock.disabled = false; });
  });
  // leaving the page (or the tab) forgets it at once
  window.addEventListener("pagehide", hide);
  document.addEventListener("visibilitychange", function () { if (document.hidden) hide(); });
})();
