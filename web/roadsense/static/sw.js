/* RoadSense notifications (Web Push). This worker only shows a notification when the website sends one, and opens
   the page it points to when it is clicked: it never touches page loads, so the site works exactly as without it. */
self.addEventListener("install", function () { self.skipWaiting(); });
self.addEventListener("activate", function (e) { e.waitUntil(self.clients.claim()); });

self.addEventListener("push", function (e) {
  var d = {};
  try { d = e.data ? e.data.json() : {}; } catch (err) { d = { body: e.data ? e.data.text() : "" }; }
  // tell an open RoadSense page it arrived (the test on My account uses this to tell where a missing one was lost)
  self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(function (list) {
    list.forEach(function (c) { c.postMessage({ type: "rs-push-arrived", tag: d.tag || "" }); });
  });
  e.waitUntil(self.registration.showNotification(d.title || "RoadSense", {
    body: d.body || "",
    tag: d.tag || undefined,                 // the same record again replaces its notification instead of adding one
    renotify: !!d.tag,
    icon: "/static/icon-192.png",
    badge: "/static/icon-192.png",
    data: { url: d.url || "/admin/" }
  }));
});

self.addEventListener("notificationclick", function (e) {
  e.notification.close();
  var url = new URL((e.notification.data && e.notification.data.url) || "/admin/", self.location.origin).href;
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(function (list) {
    for (var i = 0; i < list.length; i++) {
      var c = list[i];
      if (new URL(c.url).origin === self.location.origin && "focus" in c) {
        return c.focus().then(function (w) { return w.navigate ? w.navigate(url) : w; });
      }
    }
    return self.clients.openWindow(url);
  }));
});
