# Web Push Notification — Persibo Fans Jogja

Implementasi ini memakai Web Push API, Service Worker, VAPID, Flask, GitHub Actions,
dan Supabase. Tidak membutuhkan aplikasi Android/iOS native.

## 1. Jalankan migrasi Supabase

Buka **Supabase Dashboard → SQL Editor**, lalu jalankan seluruh isi
`supabase/push_notifications.sql`. Tabel `fixtures` dan `fixture_sync_state`
yang sudah dipakai website tetap digunakan; jangan menghapusnya.

Pastikan `SUPABASE_URL` dan `SUPABASE_SERVICE_ROLE_KEY` sudah ada di Vercel.
Gunakan service-role key hanya sebagai environment variable server-side. Jangan
menaruhnya di JavaScript, HTML, atau variabel `NEXT_PUBLIC_*`.

## 2. Buat pasangan VAPID key

Jalankan sekali di komputer tepercaya yang memiliki Python dan `cryptography`:

```bash
python - <<'PY'
import base64
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import serialization

key = ec.generate_private_key(ec.SECP256R1())
private_pem = key.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
).decode()
public = key.public_key().public_numbers()
raw = b"\x04" + public.x.to_bytes(32, "big") + public.y.to_bytes(32, "big")
public_b64 = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
print("VAPID_PUBLIC_KEY=" + public_b64)
print("VAPID_PRIVATE_KEY_BEGIN")
print(private_pem)
print("VAPID_PRIVATE_KEY_END")
PY
```

Salin public key dan private PEM ke environment variables. Jangan commit private key
ke Git. Gunakan `VAPID_SUBJECT=mailto:alamat-admin-anda`.

## 3. Environment Variables di Vercel

Di **Vercel → Project → Settings → Environment Variables**, tambahkan:

| Variable | Nilai |
|---|---|
| `SUPABASE_URL` | URL project Supabase |
| `SUPABASE_SERVICE_ROLE_KEY` | Service role key (rahasia) |
| `VAPID_PUBLIC_KEY` | Public key hasil generate |
| `VAPID_PRIVATE_KEY` | Seluruh private PEM, termasuk BEGIN/END |
| `VAPID_SUBJECT` | `mailto:alamat-admin-anda` |
| `FLASK_SECRET_KEY` | Secret stabil yang sudah digunakan aplikasi |
| `SUPABASE_FIXTURES_TABLE` | `fixtures` |

Setelah menyimpan variables, lakukan **Redeploy** agar dependency `pywebpush`
dan konfigurasi baru aktif.

Untuk development lokal, salin variabel yang relevan ke `.env` (jangan commit).

## 4. GitHub Actions

Workflow `.github/workflows/fixtures-auto-sync.yml` yang sudah ada tetap menjadi
pemicu pemeriksaan. Tambahkan/pertahankan repository secrets:

- `VERCEL_SYNC_URL`: URL endpoint sinkronisasi yang sudah dipakai workflow saat ini.
- `VERCEL_SYNC_TOKEN`: token yang sama dengan konfigurasi endpoint admin/sinkronisasi.

Workflow berjalan setiap 15 menit dan memanggil sinkronisasi fixture. Setelah
data iLeague berhasil disimpan, backend memeriksa pengingat dan perubahan skor.
Pastikan workflow aktif pada repository GitHub dan Actions tidak dinonaktifkan.

## 5. Cara kerja notifikasi

- H-1 dan H-1 jam: dijadwalkan berdasarkan tanggal dan jam kick-off yang tersedia.
- Kick-off: dikirim pada jendela 15 menit di sekitar waktu kick-off.
- Skor akhir: dikirim ketika sinkronisasi mendeteksi perubahan status menjadi
  `Selesai` beserta skor, dibandingkan dengan data sebelumnya.
- Perubahan jadwal: dikirim saat tanggal atau jam berubah dari data arsip sebelumnya.
- Log unik mencegah pengiriman duplikat untuk event pertandingan yang sama.
- Jika iLeague tidak menyediakan jam kick-off, pengingat berbasis jam tidak dikirim
  daripada menebak waktu.

Workflow berjalan setiap 15 menit. Backend juga memperpendek interval sinkronisasi
menjadi 15 menit ketika pertandingan sudah berjarak 30 jam atau kurang, agar
jendela pengingat H-1 dapat terpantau. Pengiriman tetap best-effort, bukan
real-time detik demi detik. Ketergantungan pada GitHub Actions dan ketersediaan
iLeague tetap berlaku.

## 6. Uji coba setelah deploy

1. Buka `https://persibofansjogja.web.id/jadwal` melalui HTTPS.
2. Gunakan Chrome/Edge Android atau desktop; tekan **Aktifkan Notifikasi**.
3. Izinkan notifikasi pada prompt browser.
4. Pastikan row perangkat masuk ke `push_subscriptions` di Supabase.
5. Jalankan workflow manual dari GitHub Actions untuk menguji pemrosesan.
6. Pantau `notification_logs` dan log Vercel jika ada kegagalan.

iPhone/iPad: manifest PWA dan ikon instalasi sudah disertakan. Pengguna perlu
menambahkan website ke Home Screen dari menu Share Safari, membuka ikon web app
tersebut, lalu mengizinkan notifikasi (iOS/iPadOS 16.4 atau lebih baru). Dukungan
browser dan Web Push tetap bergantung pada versi sistem operasi.

## 7. Catatan keamanan dan operasional

- Browser hanya menerima public VAPID key; private key dan Supabase service-role
  key tetap berada di backend.
- Tabel push tidak diberi policy untuk anon/authenticated. Akses hanya melalui
  backend menggunakan service-role key.
- Endpoint subscription memeriksa header Origin bila browser mengirimkannya.
- Pengguna dapat menonaktifkan notifikasi dari tombol yang sama.
- Hapus subscription kadaluarsa otomatis ketika push provider mengembalikan 404/410.
- Notifikasi hanya dikirim ke perangkat yang sudah memberikan izin dan berlangganan.
