-- Run once in Supabase SQL Editor to enable per-column manual overrides.
alter table public.fixtures
  add column if not exists manual_override_fields jsonb not null default '[]'::jsonb;

-- Preserve existing global overrides during migration by locking all editable
-- columns. Admins can then uncheck individual columns in the admin interface.
update public.fixtures
set manual_override_fields = '["date","date_iso","time","home","away","venue","score","status","matchweek","phase"]'::jsonb
where manual_override = true
  and manual_override_fields = '[]'::jsonb;
