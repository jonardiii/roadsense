/* The Online/Offline pill at the top of the Dashboard and the Live Feed (_status.html).
   It used to be written once, when the page loaded: the detector could connect the camera and the microphone a
   minute later and the pill still said Offline (or the other way round) until the page was reloaded. Now it asks
   every 5 seconds and changes by itself, like the camera and microphone pill under the live picture.
   On the Live Feed, live.js already asks the same question every 5 seconds; it passes its answer here
   (window.roadsenseStatus) instead of both asking. */
(function () {
  "use strict";
  var el = document.getElementById("sysstat");
  if (!el) return;
  var word = el.querySelector(".status-word"), dot = el.querySelector(".dot");

  function show(st) {
    if (!st || typeof st.online !== "boolean") return;
    var on = st.online, w = on ? "Online" : "Offline";
    el.classList.toggle("on", on); el.classList.toggle("off", !on);
    if (dot) { dot.classList.toggle("on", on); dot.classList.toggle("off", !on); }
    if (word && word.textContent !== w) word.textContent = w;
    if (st.online_detail) { el.title = st.online_detail; el.setAttribute("aria-label", w + ". " + st.online_detail); }
  }
  window.roadsenseStatus = show;

  if (document.getElementById("devstat")) return;   // the Live Feed: live.js asks and passes the answer to show()
  var url = el.getAttribute("data-status");
  if (!url) return;
  function poll() {
    if (document.hidden) return;
    fetch(url, { credentials: "same-origin", cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(show)
      .catch(function () {});   // signed out, or the website restarting: the next ask tries again
  }
  setInterval(poll, 5000);
  document.addEventListener("visibilitychange", poll);   // back on the tab: up to date at once
})();
