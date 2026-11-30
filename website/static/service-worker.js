/* Root-scoped service worker for Persibo Fans Jogja Web Push. */
self.addEventListener("push", (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (_) {}
  const title = data.title || "Persibo Fans Jogja";
  const options = {
    body: data.body || "Ada informasi pertandingan Persibo terbaru.",
    icon: "/static/images/LogoPFJ.webp",
    badge: "/static/images/LogoPFJ.png",
    tag: data.tag || "persibo-match-update",
    renotify: false,
    data: { url: data.url || "/jadwal" }
  };
  event.waitUntil(self.registration.showNotification(title, options));
});
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = new URL(event.notification.data && event.notification.data.url || "/jadwal", self.location.origin).href;
  event.waitUntil((async () => {
    const clientsList = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const client of clientsList) {
      if (client.url.startsWith(self.location.origin)) {
        await client.navigate(target);
        return client.focus();
      }
    }
    return self.clients.openWindow(target);
  })());
});
