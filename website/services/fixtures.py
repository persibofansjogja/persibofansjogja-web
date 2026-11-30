"""iLeague fixture retrieval and normalization services."""

import os
import re
import time
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from threading import Lock
from urllib.parse import urljoin, urlsplit, unquote

import requests
from bs4 import BeautifulSoup


ILEAGUE_SEASON_URL = "https://ileague.id/fixtures/index/LIGA_NUSANTARA_2026-27/3/0"
ILEAGUE_SUMMARY_URL = "https://ileague.id/matchweek_summary/index/LIGA_NUSANTARA_2026-27"
ILEAGUE_RESULT_PREFIX = "https://ileague.id/result/detail/"

# Cache proses lokal: membantu request berulang pada instance Vercel yang sama.
# Cache ini bersifat best-effort; serverless cold start dapat memulai cache baru.
_FIXTURES_CACHE_TTL = 300
_FIXTURES_CACHE = None
_FIXTURES_CACHE_AT = 0.0
_FIXTURES_CACHE_LOCK = Lock()


def _ileague_get(url):
    response = requests.get(
        url, timeout=(5, 12),
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
            "Referer": "https://ileague.id/home/index/LIGA_NUSANTARA_2026-27",
        }
    )
    response.raise_for_status()
    return response

def _fixture_date_from_url(url):
    match = re.search(r"/(20\d{2}-\d{2}-\d{2})/", url or "")
    if not match:
        return "", ""
    raw = match.group(1)
    try:
        dt = datetime.strptime(raw, "%Y-%m-%d")
        days = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
        months = ["Januari", "Februari", "Maret", "April", "Mei", "Juni",
                  "Juli", "Agustus", "September", "Oktober", "November", "Desember"]
        pretty = f"{days[dt.weekday()]}, {dt.day} {months[dt.month - 1]} {dt.year}"
        return raw, pretty
    except ValueError:
        return raw, raw

def _fixture_teams_from_url(url):
    # Bentuk tautan iLeague: .../tanggal/HOME_TEAM/AWAY_TEAM
    parts = (url or "").split("/")
    try:
        idx = parts.index("detail")
        home_slug, away_slug = parts[idx + 3], parts[idx + 4]
        home = home_slug.replace("_", " ")
        away = away_slug.replace("_", " ")
        return home, away
    except (ValueError, IndexError):
        return "", ""

def _fetch_persibo_fixtures():
    """Ambil seluruh jadwal Persibo dari semua pekan Liga Nusantara."""
    base = "https://ileague.id/fixtures/index/LIGA_NUSANTARA_2026-27"
    result = {
        "matches": [], "source": base,
        "updated": datetime.now(JAKARTA_TZ).strftime("%d-%m-%Y %H:%M:%S WIB"),
        "error": None
    }
    try:
        matches, seen = [], set()

        # Grup Persibo berisi 8 klub: format kandang-tandang menghasilkan 14 pekan.
        # Jangan hanya membaca pekan aktif (sebelumnya hanya /3/0).
        for week in range(1, 15):
            page_url = f"{base}/{week}/0"
            try:
                response = _ileague_get(page_url)
                soup = BeautifulSoup(response.text, "html.parser")
            except Exception:
                continue

            for link in soup.select('a[href*="/result/detail/"]'):
                href = urljoin(response.url, link.get("href", ""))
                if "PERSIBO_BOJONEGORO" not in href.upper() or href in seen:
                    continue

                home, away = _fixture_teams_from_url(href)
                home = (home or "").strip()
                away = (away or "").strip()
                date_iso, date_label = _fixture_date_from_url(href)
                if not home or not away:
                    continue
                seen.add(href)

                # Ambil konteks terdekat yang memuat kedua nama klub.
                context_text = " ".join(link.stripped_strings)
                best_length = None
                for parent in link.parents:
                    if getattr(parent, "name", None) in ("body", "html"):
                        break
                    candidate = " ".join(parent.stripped_strings)
                    upper = candidate.upper()
                    if home.upper() in upper and away.upper() in upper:
                        if best_length is None or len(candidate) < best_length:
                            context_text = candidate
                            best_length = len(candidate)
                    if best_length is not None and len(candidate) > best_length * 2:
                        break

                # Jangan mengambil skor dari teks fixture umum karena satu blok
                # HTML dapat memuat skor/angka pertandingan lain. Verifikasi hasil
                # hanya dari halaman detail pertandingan yang bersangkutan.
                score = ""
                finished = False
                kickoff = ""
                venue = ""
                detail_text = ""
                try:
                    detail_response = _ileague_get(href)
                    detail_soup = BeautifulSoup(detail_response.text, "html.parser")
                    detail_text = " ".join(detail_soup.stripped_strings)

                    # Di halaman detail iLeague skor akhir ditampilkan setelah label FT,
                    # misalnya: FT 2 : 1. Ini menghindari salah baca 2-2 dari halaman jadwal.
                    detail_ft = re.search(
                        r"\bFT\s*(\d{1,2})\s*:\s*(\d{1,2})\b",
                        detail_text, re.I
                    )
                    if detail_ft:
                        score = f"{detail_ft.group(1)} - {detail_ft.group(2)}"
                        finished = True

                    # Waktu kick-off di halaman detail ditampilkan sebagai
                    # "Kick Off 15:30 WIB". Longgarkan spasi/line break HTML.
                    kickoff_detail = re.search(
                        r"Kick\s*Off\s*[:：]?\s*(\d{1,2})\s*:\s*(\d{2})",
                        detail_text, re.I
                    )
                    if not kickoff_detail:
                        kickoff_detail = re.search(
                            r"(\d{1,2})\s*:\s*(\d{2})\s*WIB",
                            detail_text, re.I
                        )
                    if kickoff_detail:
                        kickoff = (
                            f"{kickoff_detail.group(1).zfill(2)}:"
                            f"{kickoff_detail.group(2)}"
                        )

                    # Stadion berada tepat di bawah tanggal pada halaman detail,
                    # contohnya "Stadion Letjen H. Soedirman , Bojonegoro".
                    venue_detail = re.search(
                        r"\b(Stadion\s+[^,|]+)",
                        detail_text, re.I
                    )
                    if venue_detail:
                        venue = re.sub(
                            r"\s+", " ", venue_detail.group(1)
                        ).strip(" ,")
                except Exception:
                    # Jika halaman detail gagal diakses, jangan menebak skor.
                    pass

                # Waktu dari kartu fixture hanya dipakai bila detail tidak
                # menyediakan Kick Off.
                if not kickoff:
                    time_match = re.search(
                        r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)",
                        context_text
                    )
                    if time_match:
                        kickoff = (
                            f"{time_match.group(1).zfill(2)}:"
                            f"{time_match.group(2)}"
                        )

                # Gunakan venue hasil halaman detail. Tambahkan fallback hanya
                # untuk pertandingan yang sudah terkonfirmasi sebelumnya.
                if not venue and (home.upper(), away.upper(), date_iso) == (
                    "PERSIBO BOJONEGORO", "GRESIK UNITED FC", "2026-11-22"
                ):
                    venue = "Stadion Letjen H. Soedirman"
                if not venue and (home.upper(), away.upper(), date_iso) == (
                    "PERSIBO BOJONEGORO", "PERSIPA", "2026-11-13"
                ):
                    venue = "Stadion Letjen H. Soedirman"

                # Normalisasi aman: hilangkan awalan "Stadion" yang terduplikasi
                # dan jangan tampilkan 00:00 sebagai jam kick-off jika sumber
                # tidak menyediakan waktu pertandingan.
                venue = re.sub(r"^(?:Stadion\\s+){2,}", "Stadion ", venue, flags=re.I)
                venue = re.sub(r"\\s+", " ", venue).strip(" ,") if venue else ""
                if kickoff == "00:00":
                    kickoff = ""

                matches.append({
                    "raw": f"{home} vs {away}",
                    "cells": [],
                    "date": date_label,
                    "date_iso": date_iso,
                    "time": kickoff,
                    "home": home,
                    "away": away,
                    "opponent": away if "PERSIBO" in home.upper() else home,
                    "venue": venue,
                    "score": score,
                    "status": "Selesai" if finished else "Terjadwal",
                    "match_url": href,
                    "matchweek": week
                })

        matches.sort(key=lambda m: (m.get("date_iso") or "9999-99-99", m.get("matchweek", 99)))
        result["matches"] = matches
        result["pages_checked"] = 14
        if not matches:
            result["error"] = "Belum ditemukan tautan detail pertandingan Persibo pada 14 pekan jadwal iLeague."
    except Exception as exc:
        result["error"] = "Halaman jadwal iLeague belum dapat dimuat."
        result["detail"] = str(exc)[:240]
    return result


def _supabase_config():
    """Return server-side Supabase REST configuration, if enabled."""
    url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    key = (os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or "").strip()
    table = os.getenv("SUPABASE_FIXTURES_TABLE", "fixtures").strip()
    if not url or not key or not url.startswith("https://"):
        return None
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table):
        return None
    return url, key, table




SYNC_STATE_TABLE = "fixture_sync_state"
JAKARTA_TZ = ZoneInfo("Asia/Jakarta")


def _format_wib_datetime(value):
    """Format archive timestamps as dd-mm-yyyy hh:mm:ss WIB."""
    if not value:
        return ""
    if isinstance(value, datetime):
        parsed = value
    else:
        raw = str(value).strip()
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            # Preserve an unrecognized legacy value rather than displaying a
            # fabricated timestamp. Known ISO values are always normalized.
            return raw
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=JAKARTA_TZ)
    return parsed.astimezone(JAKARTA_TZ).strftime("%d-%m-%Y %H:%M:%S WIB")


def _sync_state_request(method="GET", row=None):
    """Read/write the singleton auto-sync state using the server-side key."""
    config = _supabase_config()
    if not config:
        raise RuntimeError("Konfigurasi Supabase belum tersedia.")
    url, key, _ = config
    endpoint = f"{url}/rest/v1/{SYNC_STATE_TABLE}"
    headers = _supabase_headers(
        key,
        "resolution=merge-duplicates,return=representation" if method == "POST" else None,
    )
    if method == "GET":
        response = requests.get(
            endpoint, headers=headers,
            params={"select": "*", "id": "eq.1", "limit": "1"}, timeout=10,
        )
    else:
        response = requests.post(
            endpoint, headers=headers, params={"on_conflict": "id"},
            json=[row], timeout=10,
        )
    _check_supabase_response(response, f"{method} {SYNC_STATE_TABLE}")
    if method == "GET":
        payload = response.json()
        return payload[0] if isinstance(payload, list) and payload else None
    payload = response.json() if response.content else []
    return payload[0] if isinstance(payload, list) and payload else row


def get_fixture_auto_sync_state():
    """Return last automatic/manual sync state for the admin dashboard."""
    try:
        return _sync_state_request("GET")
    except Exception as exc:
        return {"last_status": "unknown", "last_message": str(exc)[:300], "state_error": True}


def _next_fixture_and_interval(now=None):
    """Choose polling interval based on the next scheduled Persibo kickoff (WIB)."""
    now = now or datetime.now(JAKARTA_TZ)
    archive = _load_saved_fixtures() or {}
    upcoming = []
    for match in archive.get("matches", []):
        status = (match.get("status") or "").strip().lower()
        if status in {"selesai", "dibatalkan", "cancelled", "finished"}:
            continue
        raw_date = (match.get("date_iso") or "").strip()
        if not raw_date:
            continue
        raw_time = (match.get("time") or "23:59").strip()
        try:
            kickoff = datetime.strptime(
                f"{raw_date} {raw_time[:5]}", "%Y-%m-%d %H:%M"
            ).replace(tzinfo=JAKARTA_TZ)
        except ValueError:
            continue
        upcoming.append(kickoff)

    future = [kickoff for kickoff in upcoming if kickoff >= now - timedelta(hours=3)]
    next_match = min(future) if future else None
    if next_match is None:
        return None, 720
    delta_minutes = (next_match - now).total_seconds() / 60
    if -180 <= delta_minutes <= 180:
        interval = 15
    elif delta_minutes <= 30 * 60:
        # Keep the H-1 notification window observable despite scheduler jitter.
        interval = 15
    elif delta_minutes <= 72 * 60:
        interval = 60
    else:
        interval = 360
    return next_match, interval


def fixture_auto_sync_due(now=None):
    """Return (due, interval, state) and throttle GitHub's 15-minute polling."""
    now = now or datetime.now(JAKARTA_TZ)
    state = _sync_state_request("GET")
    _, interval = _next_fixture_and_interval(now)
    if not state or not state.get("last_checked_at"):
        return True, interval, state
    try:
        last = datetime.fromisoformat(state["last_checked_at"].replace("Z", "+00:00"))
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        elapsed = (now.astimezone(timezone.utc) - last.astimezone(timezone.utc)).total_seconds() / 60
    except (TypeError, ValueError):
        return True, interval, state
    # Failed runs retry in 15 minutes rather than waiting for the normal cadence.
    required = 15 if state.get("last_status") == "failed" else interval
    return elapsed >= required, interval, state


def record_fixture_sync_state(status, message="", source="automatic", interval_minutes=None,
                              found=0, saved=0, skipped_manual=0, now=None):
    """Persist monitoring metadata without touching the fixture archive."""
    now = now or datetime.now(JAKARTA_TZ)
    if interval_minutes is None:
        _, interval_minutes = _next_fixture_and_interval(now)
    next_run = now + timedelta(minutes=15 if status == "failed" else interval_minutes)
    row = {
        "id": 1,
        "last_checked_at": now.astimezone(timezone.utc).isoformat(),
        "last_status": status,
        "last_source": source,
        "last_message": (message or "")[:500],
        "next_run_at": next_run.astimezone(timezone.utc).isoformat(),
        "interval_minutes": int(interval_minutes),
        "found_count": int(found or 0),
        "saved_count": int(saved or 0),
        "skipped_manual": int(skipped_manual or 0),
        "updated_at": now.astimezone(timezone.utc).isoformat(),
    }
    _sync_state_request("POST", row)
    return row


def _supabase_headers(key, prefer=None):
    headers = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if prefer:
        headers["Prefer"] = prefer
    return headers


def _check_supabase_response(response, operation):
    """Raise an actionable error while keeping credentials out of diagnostics."""
    if response.ok:
        return
    try:
        payload = response.json()
        detail = payload.get("message") or payload.get("details") or payload.get("hint") or str(payload)
        code = payload.get("code")
    except (ValueError, AttributeError):
        detail = (response.text or "").strip()[:1200]
        code = None
    parts = [f"Supabase {operation} gagal (HTTP {response.status_code})"]
    if code:
        parts.append(f"kode={code}")
    if detail:
        parts.append(f"detail={str(detail)[:1200]}")
    raise RuntimeError("; ".join(parts))


def _fixture_identity(value):
    """Canonical identity for an iLeague fixture URL despite query/trailing-slash variants."""
    value = (value or "").strip()
    if not value:
        return ""
    parts = urlsplit(value)
    if not parts.scheme or not parts.netloc:
        return value.rstrip("/").casefold()
    host = (parts.hostname or "").casefold()
    port = f":{parts.port}" if parts.port else ""
    path = unquote(parts.path or "").rstrip("/").casefold()
    return f"{host}{port}{path}"


def _load_saved_fixtures():
    """Read the permanent archive; return None when persistence is not configured."""
    config = _supabase_config()
    if not config:
        return None
    url, key, table = config
    response = requests.get(
        f"{url}/rest/v1/{table}",
        headers=_supabase_headers(key),
        params={"select": "*", "order": "date_iso.asc", "limit": "2000"},
        timeout=12,
    )
    response.raise_for_status()
    records = response.json()
    matches = []
    record_rows = records if isinstance(records, list) else []
    for row in record_rows:
        item = {k: row.get(k) for k in (
            "raw", "date", "date_iso", "time", "home", "away", "opponent",
            "venue", "score", "status", "match_url", "matchweek", "manual_override", "manual_override_fields", "phase"
        )}
        item["cells"] = []
        matches.append(item)
    matches.sort(key=lambda m: (m.get("date_iso") or "9999-99-99", m.get("matchweek") or 99))
    return {
        "matches": matches,
        "source": ILEAGUE_SEASON_URL,
        "updated": _format_wib_datetime(
            max((row.get("updated_at", "") for row in record_rows if isinstance(row, dict)), default="")
        ),
        "error": None,
        "storage": "supabase",
        "archived": True,
    }


def _save_fixtures(matches):
    """Upsert iLeague fixtures, matching existing archive rows by canonical URL."""
    config = _supabase_config()
    if not config or not matches:
        return 0
    url, key, table = config
    fields = ("date", "date_iso", "time", "home", "away", "venue", "score",
              "status", "matchweek", "phase")
    response = requests.get(
        f"{url}/rest/v1/{table}", headers=_supabase_headers(key),
        params={"select": "match_url,source,updated_at," + ",".join(fields) +
                ",manual_override,manual_override_fields", "limit": "2000"},
        timeout=12,
    )
    _check_supabase_response(response, "membaca override per kolom")
    existing_rows = [
        r for r in response.json()
        if isinstance(r, dict) and r.get("match_url")
    ]
    existing_by_identity = {}
    for record in existing_rows:
        identity = _fixture_identity(record.get("match_url"))
        if not identity:
            continue
        current = existing_by_identity.get(identity)
        # If earlier syncs created duplicate URL variants, prefer the admin row
        # so the next upsert refreshes that visible record instead of leaving
        # stale edited data behind.
        priority = (
            1 if record.get("source") == "admin" else 0,
            1 if record.get("manual_override_fields") else 0,
            str(record.get("updated_at") or ""),
        )
        current_priority = (
            1 if current and current.get("source") == "admin" else 0,
            1 if current and current.get("manual_override_fields") else 0,
            str(current.get("updated_at") or "") if current else "",
        )
        if current is None or priority > current_priority:
            existing_by_identity[identity] = record

    saved_count = 0
    for match in matches:
        source_url = (match.get("match_url") or "").strip()
        if not source_url:
            continue
        old = existing_by_identity.get(_fixture_identity(source_url), {})
        # Preserve the existing unique key so URL variants update the same row
        # rather than inserting a duplicate and leaving stale admin data visible.
        archive_url = (old.get("match_url") or source_url).strip()

        stored_locks = old.get("manual_override_fields")
        if stored_locks is None:
            locked = set(fields) if old.get("manual_override") else set()
        else:
            locked = set(stored_locks) & set(fields)

        row = {
            "match_url": archive_url,
            "raw": "",
            "opponent": "",
            "source": "ileague",
            "manual_override_fields": sorted(locked),
            "manual_override": bool(locked),
        }
        for field in fields:
            if field in locked:
                row[field] = old.get(
                    field, match.get(field, "Terjadwal" if field == "status" else "")
                )
            else:
                row[field] = match.get(
                    field, "Terjadwal" if field == "status" else ""
                )

        home = row.get("home") or ""
        away = row.get("away") or ""
        row["raw"] = f"{home} vs {away}".strip()
        row["opponent"] = away if "PERSIBO" in home.upper() else home

        saved = requests.post(
            f"{url}/rest/v1/{table}",
            headers=_supabase_headers(key, "resolution=merge-duplicates,return=minimal"),
            params={"on_conflict": "match_url"},
            json=[row],
            timeout=15,
        )
        try:
            _check_supabase_response(saved, f"menyimpan arsip pertandingan {archive_url}")
        except Exception as exc:
            raise RuntimeError(
                f"{exc}; pertandingan={archive_url}; kolom={','.join(sorted(row.keys()))}"
            ) from exc
        saved_count += 1
    return saved_count


def _upsert_admin_fixture(match_url, values):
    """Insert or update one fixture with a persistent administrator override."""
    config = _supabase_config()
    if not config:
        raise RuntimeError("Konfigurasi Supabase belum tersedia.")
    url, key, table = config
    # Lock only columns explicitly selected by the administrator.
    editable = {"date", "date_iso", "time", "home", "away", "venue",
                "score", "status", "matchweek", "phase"}
    requested_locks = values.get("manual_override_fields")
    row = {"match_url": match_url, "source": "admin"}
    row.update({k: v for k, v in values.items() if k in editable})
    if requested_locks is None:
        requested_locks = [k for k in values if k in editable]
    requested_locks = sorted(set(requested_locks) & editable)
    row["manual_override_fields"] = requested_locks
    row["manual_override"] = bool(requested_locks)
    if "home" in row or "away" in row:
        row["raw"] = f"{row.get('home', '')} vs {row.get('away', '')}".strip()
    if row.get("home") and row.get("away"):
        row["opponent"] = row["away"] if "PERSIBO" in row["home"].upper() else row["home"]
    if row.get("date_iso"):
        try:
            dt = datetime.strptime(row["date_iso"], "%Y-%m-%d")
            days = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
            months = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober", "November", "Desember"]
            row["date"] = f"{days[dt.weekday()]}, {dt.day} {months[dt.month - 1]} {dt.year}"
        except ValueError:
            pass
    # Capture the pre-edit schedule so an admin time/date change can notify
    # subscribers immediately; after the upsert the old value is no longer in
    # the archive and a later sync cannot reconstruct it.
    previous = None
    try:
        previous_response = requests.get(
            f"{url}/rest/v1/{table}", headers=_supabase_headers(key),
            params={"select": "match_url,date_iso,time,home,away,status,score",
                    "match_url": f"eq.{match_url}", "limit": "1"}, timeout=10,
        )
        _check_supabase_response(previous_response, "membaca jadwal sebelum edit admin")
        previous_rows = previous_response.json()
        previous = previous_rows[0] if isinstance(previous_rows, list) and previous_rows else None
    except Exception:
        # Saving the admin's edit remains possible even if the optional
        # pre-edit lookup is unavailable.
        previous = None

    response = requests.post(
        f"{url}/rest/v1/{table}",
        headers=_supabase_headers(key, "resolution=merge-duplicates,return=minimal"),
        params={"on_conflict": "match_url"},
        json=[row],
        timeout=15,
    )
    _check_supabase_response(response, "menyimpan perubahan jadwal admin")

    if previous:
        old_date = (previous.get("date_iso") or "").strip()
        old_time = (previous.get("time") or "").strip()[:5]
        new_date = (row.get("date_iso") or previous.get("date_iso") or "").strip()
        new_time = (row.get("time") or previous.get("time") or "").strip()[:5]
        if (old_date, old_time) != (new_date, new_time) and (old_date or old_time):
            try:
                from .push_notifications import _deliver
                effective = dict(previous)
                effective.update(row)
                effective["date_iso"] = new_date
                effective["time"] = new_time
                _deliver(
                    effective, "change", "JADWAL PERSIBO BERUBAH",
                    f"{effective.get('home', '')} vs {effective.get('away', '')}: "
                    f"jadwal terbaru {effective.get('date', new_date)} "
                    f"{new_time or '(jam belum tersedia)'} WIB.",
                    f"{old_date}:{old_time}->{new_date}:{new_time}",
                )
            except Exception:
                # Do not roll back a successfully saved admin edit because a
                # push provider is temporarily unavailable. The error remains
                # observable through the notification delivery log where possible.
                pass


def _set_fixture_phase(match_url, phase):
    """Update only the phase field without marking the fixture as a full manual override."""
    config = _supabase_config()
    if not config:
        raise RuntimeError("Konfigurasi Supabase belum tersedia.")
    url, key, table = config
    response = requests.patch(
        f"{url}/rest/v1/{table}",
        headers=_supabase_headers(key, "return=minimal"),
        params={"match_url": f"eq.{match_url}"},
        json={"phase": phase or ""},
        timeout=15,
    )
    _check_supabase_response(response, "memperbarui fase turnamen")


def sync_persibo_fixtures():
    """Fetch source and persist any observed rows; never clear the archive."""
    result = _fetch_persibo_fixtures()
    if result.get("matches") and not result.get("error"):
        try:
            protected_config = _supabase_config()
            protected_count = 0
            if protected_config:
                url, key, table = protected_config
                protected_response = requests.get(
                    f"{url}/rest/v1/{table}", headers=_supabase_headers(key),
                    params={"select": "match_url", "manual_override": "eq.true", "limit": "2000"}, timeout=12,
                )
                _check_supabase_response(protected_response, "membaca override manual")
                protected_urls = {r.get("match_url") for r in protected_response.json() if isinstance(r, dict)}
                protected_count = sum(1 for m in result["matches"] if m.get("match_url") in protected_urls)
            previous_by_url = {}
            if protected_config:
                previous_response = requests.get(
                    f"{url}/rest/v1/{table}", headers=_supabase_headers(key),
                    params={"select": "match_url,date_iso,time,home,away,status,score",
                            "limit": "2000"}, timeout=12,
                )
                _check_supabase_response(previous_response, "membaca data sebelum sinkronisasi")
                previous_by_url = {
                    row.get("match_url"): row for row in previous_response.json()
                    if isinstance(row, dict) and row.get("match_url")
                }
            result["saved_count"] = _save_fixtures(result["matches"])
            result["skipped_manual"] = protected_count
            result["storage"] = "supabase" if _supabase_config() else "memory-only"
            if protected_config:
                try:
                    from .push_notifications import process_match_notifications
                    # Notification decisions must use the effective archive after
                    # upsert, not the raw iLeague response. This preserves admin
                    # manual_override values (including date/time) as the source
                    # of truth for reminders.
                    effective_archive = _load_saved_fixtures()
                    notification_matches = (
                        effective_archive.get("matches", [])
                        if isinstance(effective_archive, dict) else []
                    )
                    if not notification_matches:
                        # Fail safe: retain source matches if the archive read is
                        # unexpectedly empty, but expose the condition in result.
                        notification_matches = result["matches"]
                        result["notification_warning"] = (
                            "Arsip efektif kosong; pemeriksaan notifikasi memakai data sumber."
                        )
                    result["notifications"] = process_match_notifications(
                        notification_matches, previous_by_url=previous_by_url
                    )
                except Exception as notification_error:
                    # Notification failure must not invalidate fixture synchronization.
                    result["notification_error"] = str(notification_error)[:500]
        except Exception as exc:
            result["storage_error"] = str(exc)[:1600]
    return result


def _get_persibo_fixtures():
    """Serve the permanent archive; source scraping is initiated by an admin only."""
    global _FIXTURES_CACHE, _FIXTURES_CACHE_AT

    if _supabase_config():
        try:
            saved = _load_saved_fixtures()
            # An empty archive is still authoritative: public visits must not
            # trigger an implicit iLeague scrape in manual-sync mode.
            return saved or {
                "matches": [], "source": ILEAGUE_SEASON_URL,
                "updated": "", "error": "Arsip pertandingan belum diisi oleh admin.",
                "storage": "supabase", "archived": True,
            }
        except requests.RequestException as exc:
            return {
                "matches": [], "source": ILEAGUE_SEASON_URL,
                "updated": "", "error": "Arsip Supabase sementara tidak dapat diakses.",
                "detail": str(exc)[:160], "storage": "supabase", "archived": True,
            }

    # Legacy fallback when Supabase has not yet been configured.
    now = time.monotonic()
    with _FIXTURES_CACHE_LOCK:
        if _FIXTURES_CACHE is not None and now - _FIXTURES_CACHE_AT < _FIXTURES_CACHE_TTL:
            return deepcopy(_FIXTURES_CACHE)
        result = _fetch_persibo_fixtures()
        if result.get("matches") and not result.get("error"):
            _FIXTURES_CACHE = deepcopy(result)
            _FIXTURES_CACHE_AT = time.monotonic()
            return result
        if _FIXTURES_CACHE is not None:
            fallback = deepcopy(_FIXTURES_CACHE)
            fallback["error"] = result.get("error") or "Sumber jadwal sementara tidak tersedia."
            return fallback
        return result


def _ileague_fixtures_diagnostics():
    """Diagnostik struktur fixture beserta tautan detail Persibo."""
    output = {"fixtures_url": ILEAGUE_SEASON_URL, "summary_url": ILEAGUE_SUMMARY_URL}
    try:
        response = _ileague_get(ILEAGUE_SEASON_URL)
        soup = BeautifulSoup(response.text, "html.parser")
        links = []
        for link in soup.select('a[href*="/result/detail/"]'):
            href = urljoin(response.url, link.get("href", ""))
            if "PERSIBO_BOJONEGORO" in href.upper():
                links.append({
                    "text": " ".join(link.stripped_strings),
                    "href": href,
                    "context": " ".join(link.parent.stripped_strings)[:500]
                })
        output["fixtures"] = {
            "http_status": response.status_code,
            "final_url": response.url,
            "page_title": soup.title.get_text(" ", strip=True) if soup.title else "",
            "html_length": len(response.text),
            "persibo_match_links": links[:30]
        }
    except Exception as exc:
        output["fixtures"] = {"error": str(exc)[:300]}
    return output
