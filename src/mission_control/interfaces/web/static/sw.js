// Makes the monitor installable as an app. Pages and data always come from the local server:
// nothing is cached, so the app never shows a stale mission or an old approval state.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", () => {});
