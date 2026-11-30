/* "Notifications on this device" on My account (administrators) and Profile (drivers): turn Web Push on or off for this browser, and send a test. */
(function () {
  var box = document.getElementById("push-panel");
  if (!box) return;
  var state = box.querySelector(".push-state"), on = box.querySelector("[data-push=on]"),
      off = box.querySelector("[data-push=off]"), test = box.querySelector("[data-push=test]");
  var csrf = box.getAttribute("data-csrf");
  var ON = box.getAttribute("data-on-text") || "On. This device gets RoadSense notifications.";   // (said per page)

  function say(text, tone) { state.textContent = text; state.className = "push-state" + (tone ? " " + tone : ""); }
  function show(subscribed) { on.hidden = subscribed; off.hidden = test.hidden = !subscribed; }
  function post(url, fields) {
    var body = new FormData();
    body.append("csrf_token", csrf);
    Object.keys(fields || {}).forEach(function (k) { body.append(k, fields[k]); });
    return fetch(url, { method: "POST", body: body, credentials: "same-origin" }).then(function (r) { return r.json(); });
  }
  function keyBytes(b64) {
    var s = (b64 + "===".slice((b64.length + 3) % 4)).replace(/-/g, "+").replace(/_/g, "/"), raw = atob(s);
    var out = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  }

  if (box.getAttribute("data-ready") !== "1") {
    say("Notifications are not set up on the website's computer yet: install the pywebpush package there (pip install pywebpush) and restart the website.", "warn");
    on.hidden = true; return;
  }
  if (!window.isSecureContext || !("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
    say("This browser cannot get notifications from this address. Browsers only allow them on a secure address: on the website's own computer open it as http://127.0.0.1:5000; a phone needs the website on https://.", "warn");
    on.hidden = true; return;
  }
  if (Notification.permission === "denied") {
    say("Notifications are blocked for this site in this browser. Allow them in the site settings (the icon left of the address), then reload.", "warn");
    on.hidden = true; return;
  }

  var reg = null;
  navigator.serviceWorker.register("/sw.js", { scope: "/" }).then(function (r) {
    reg = r;
    return r.pushManager.getSubscription();
  }).then(function (sub) {
    show(!!sub);
    say(sub ? ON : "Off on this device.", sub ? "ok" : "");
    if (sub) post(box.getAttribute("data-subscribe"), { subscription: JSON.stringify(sub) });   // (kept up to date)
  }).catch(function () { say("Notifications could not be started in this browser.", "warn"); on.hidden = true; });

  on.addEventListener("click", function () {
    on.disabled = true;
    Notification.requestPermission().then(function (p) {
      if (p !== "granted") throw new Error("Notifications were not allowed.");
      return fetch(box.getAttribute("data-key"), { credentials: "same-origin" }).then(function (r) { return r.json(); });
    }).then(function (j) {
      if (!j.ok) throw new Error(j.error);
      return (reg || navigator.serviceWorker.ready).pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(j.key) });
    }).then(function (sub) {
      return post(box.getAttribute("data-subscribe"), { subscription: JSON.stringify(sub) });
    }).then(function (j) {
      if (!j.ok) throw new Error(j.error);
      show(true); say(ON, "ok");
    }).catch(function (err) {
      var m = err && err.message ? err.message : "";
      if (/registration failed|push service|AbortError/i.test(m + (err && err.name || ""))) {
        m = "This browser could not reach its notification service. It needs the internet, and Chrome, Edge or Firefox (Safari on an iPhone only for a site added to the Home Screen).";
      }
      say(m || "Notifications could not be turned on.", "warn");
    }).then(function () { on.disabled = false; });
  });

  off.addEventListener("click", function () {
    (reg ? reg.pushManager.getSubscription() : Promise.resolve(null)).then(function (sub) {
      if (!sub) return null;
      var endpoint = sub.endpoint;
      return sub.unsubscribe().then(function () { return post(box.getAttribute("data-unsubscribe"), { endpoint: endpoint }); });
    }).then(function () { show(false); say("Off on this device.", ""); });
  });

  // The test follows the notification all the way: the website hands it to the browser's notification service, the
  // service brings it to this browser's worker (which tells this page), and the worker shows it. Where it stops
  // says what to fix.
  var waitingFor = null;
  navigator.serviceWorker.addEventListener("message", function (e) {
    if (!e.data || e.data.type !== "rs-push-arrived" || e.data.tag !== "rs-test" || !waitingFor) return;
    clearTimeout(waitingFor); waitingFor = null;
    say("The test reached this browser and was shown. If you did not see it, Windows is hiding it: open Windows Settings, " +
        "System, Notifications, turn notifications on for this browser (Chrome or Edge), and turn Do not disturb off.", "ok");
    test.disabled = false;
  });
  test.addEventListener("click", function () {
    test.disabled = true;
    say("Sending a test…", "");
    post(box.getAttribute("data-test")).then(function (j) {
      if (!j.ok) { say(j.error || "Not delivered.", "warn"); test.disabled = false; return; }
      say("The notification service took it. Waiting for it to reach this browser…", "");
      waitingFor = setTimeout(function () {
        waitingFor = null; test.disabled = false;
        say("The notification service took the test, but it has not reached this browser in 20 seconds. Check that this " +
            "browser may run in the background (Chrome: Settings, System, \"Continue running background apps\"), that a VPN " +
            "or firewall is not blocking it, then turn notifications off and on again here.", "warn");
      }, 20000);
    }).catch(function () { say("Could not reach the website.", "warn"); test.disabled = false; });
  });
})();
