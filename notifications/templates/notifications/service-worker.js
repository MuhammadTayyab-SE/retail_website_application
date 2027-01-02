// Shows notifications sent by the store. It does not store pages, so nobody sees old prices.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));

self.addEventListener('push', event => {
  let message = {};
  try { message = event.data.json(); } catch { /* A notification must still be shown. */ }
  event.waitUntil(self.registration.showNotification(message.title || 'Shera Store', {
    body: message.body || '',
    icon: '{{ icon|escapejs }}',
    badge: '{{ icon|escapejs }}',
    data: { url: message.url || '/' },
  }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const url = new URL(event.notification.data.url, self.location.origin);
  if (url.origin !== self.location.origin) return;
  event.waitUntil((async () => {
    const pages = await self.clients.matchAll({ type: 'window' });
    const open = pages.find(page => page.url === url.href);
    return open ? open.focus() : self.clients.openWindow(url.href);
  })());
});
