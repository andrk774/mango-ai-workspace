// Wait for explicit approval or the last tab to close. Never cache project data.
self.addEventListener("message", (e) => {
  if (e.data === "activate") e.waitUntil(self.skipWaiting());
});
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (e) => {
  if (e.request.mode === "navigate")
    e.respondWith(
      fetch(e.request).catch(
        () =>
          new Response(
            '<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Mango AI</title><h1>Нет связи с сервером</h1><p>Файлы хранятся в рабочей области на сервере. Проверьте Wi-Fi, адрес сервера и доступность локальной сети или VPN. Сохраните несохранённые правки в открытой вкладке до её закрытия. После восстановления связи войдите заново.</p><a href="/">Подключиться снова</a>',
            { headers: { "content-type": "text/html; charset=utf-8" } },
          ),
      ),
    );
});
