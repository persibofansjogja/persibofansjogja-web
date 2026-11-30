(() => {
  "use strict";
  const button = document.getElementById("push-subscribe");
  if (!button) return;
  const status = document.getElementById("push-status");
  const PREF_KEY = "pfj-push-preferences";
  const ENDPOINT_KEY = "pfj-push-endpoint";

  const say = (message) => { if (status) status.textContent = message; };
  const preferences = () => {
    const result = {};
    document.querySelectorAll("[data-push-pref]").forEach((input) => {
      result[input.dataset.pushPref] = input.checked;
    });
    return result;
  };
  const b64ToBytes = (value) => {
    const padding = "=".repeat((4 - value.length % 4) % 4);
    const base64 = (value + padding).replace(/-/g, "+").replace(/_/g, "/");
    return Uint8Array.from(atob(base64), (char) => char.charCodeAt(0));
  };
  const post = async (url, body) => {
    const response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify(body)
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "Permintaan notifikasi gagal.");
    return payload;
  };

  async function init() {
    if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
      button.disabled = true;
      say("Browser atau perangkat ini belum mendukung Web Push. Coba Chrome atau Edge terbaru.");
      return;
    }
    try {
      const registration = await navigator.serviceWorker.register("/service-worker.js", { scope: "/" });
      const existing = await registration.pushManager.getSubscription();
      if (existing) {
        button.textContent = "NONAKTIFKAN NOTIFIKASI";
        say("Notifikasi sudah aktif pada perangkat ini.");
        document.querySelectorAll("[data-push-pref]").forEach((input) => {
          const saved = JSON.parse(localStorage.getItem(PREF_KEY) || "{}");
          if (Object.prototype.hasOwnProperty.call(saved, input.dataset.pushPref)) {
            input.checked = !!saved[input.dataset.pushPref];
          }
        });
      }
      button.addEventListener("click", async () => {
        button.disabled = true;
        try {
          const current = await registration.pushManager.getSubscription();
          if (current) {
            await post("/api/push/unsubscribe", { endpoint: current.endpoint });
            await current.unsubscribe();
            localStorage.removeItem(ENDPOINT_KEY);
            button.textContent = "AKTIFKAN NOTIFIKASI";
            say("Notifikasi dinonaktifkan pada perangkat ini.");
            return;
          }
          const permission = await Notification.requestPermission();
          if (permission !== "granted") {
            say("Izin notifikasi belum diberikan. Ubah izin situs melalui pengaturan browser.");
            return;
          }
          const keyResponse = await fetch("/api/push/vapid-public-key", { credentials: "same-origin" });
          const keyData = await keyResponse.json();
          if (!keyResponse.ok || !keyData.publicKey) throw new Error(keyData.error || "Kunci notifikasi belum tersedia.");
          const subscription = await registration.pushManager.subscribe({
            userVisibleOnly: true,
            applicationServerKey: b64ToBytes(keyData.publicKey)
          });
          const prefs = preferences();
          await post("/api/push/subscribe", { subscription: subscription.toJSON(), preferences: prefs });
          localStorage.setItem(PREF_KEY, JSON.stringify(prefs));
          localStorage.setItem(ENDPOINT_KEY, subscription.endpoint);
          button.textContent = "NONAKTIFKAN NOTIFIKASI";
          say("Berhasil! Perangkat ini terdaftar untuk menerima notifikasi Persibo.");
        } catch (error) {
          say(error.message || "Terjadi kesalahan saat mengatur notifikasi.");
        } finally {
          button.disabled = false;
        }
      });
      document.querySelectorAll("[data-push-pref]").forEach((input) => {
        input.addEventListener("change", async () => {
          const subscription = await registration.pushManager.getSubscription();
          const prefs = preferences();
          localStorage.setItem(PREF_KEY, JSON.stringify(prefs));
          if (subscription) {
            try {
              await post("/api/push/preferences", { endpoint: subscription.endpoint, preferences: prefs });
              say("Preferensi notifikasi diperbarui.");
            } catch (error) { say(error.message); }
          }
        });
      });
    } catch (error) {
      button.disabled = true;
      say("Fitur notifikasi belum dapat dimuat. Pastikan website menggunakan HTTPS.");
    }
  }
  init();
})();
