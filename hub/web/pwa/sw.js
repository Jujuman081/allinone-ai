// AIO Hub phone app: caches the page shell so the app opens offline (it then says the PC is unreachable), and shows push notifications.
const CACHE = "aio-phone-v1";
self.addEventListener("install", e => { e.waitUntil(caches.open(CACHE).then(c => c.addAll(["/m/", "/m/manifest.webmanifest", "/m/icon-192.png"])).then(() => self.skipWaiting())); });
self.addEventListener("activate", e => { e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())); });
self.addEventListener("fetch", e => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.pathname.startsWith("/m/api/") || u.pathname === "/m/ws") return;     // data is never cached
  if (u.pathname === "/m/" || u.pathname === "/m") {
    e.respondWith(fetch(e.request).then(r => { const c = r.clone(); caches.open(CACHE).then(x => x.put("/m/", c)); return r; }).catch(() => caches.match("/m/")));
  }
});
self.addEventListener("push", e => {
  let d = {}; try { d = e.data ? e.data.json() : {}; } catch (x) { d = { title: "AIO Hub", body: e.data ? e.data.text() : "" }; }
  e.waitUntil(self.registration.showNotification(d.title || "AIO Hub", { body: d.body || "", icon: "/m/icon-192.png", badge: "/m/icon-192.png", tag: d.tag || "aio", data: d.data || {}, vibrate: [120, 60, 120] }));
});
self.addEventListener("notificationclick", e => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: "window" }).then(cs => { for (const c of cs) { if (c.url.includes("/m/")) return c.focus(); } return self.clients.openWindow("/m/"); }));
});
