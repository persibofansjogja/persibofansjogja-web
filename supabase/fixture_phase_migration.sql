-- Jalankan sekali di Supabase SQL Editor sebelum deploy versi website ini.
-- Menambahkan kolom fase turnamen tanpa mengubah data pertandingan yang sudah ada.
alter table public.fixtures
add column if not exists phase text not null default '';
