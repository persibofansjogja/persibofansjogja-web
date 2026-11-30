"""Web Push subscription storage and match notification delivery."""
import base64
import json
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests

from .fixtures import _supabase_config, _supabase_headers, _check_supabase_response

JAKARTA = ZoneInfo("Asia/Jakarta")
SUBSCRIPTIONS_TABLE = "push_subscriptions"
LOGS_TABLE = "notification_logs"


def _push_config():
    private_key = os.getenv("VAPID_PRIVATE_KEY", "").strip().replace("\\n", "\n")
    subject = os.getenv("VAPID_SUBJECT", "mailto:admin@persibofansjogja.web.id").strip()
    public_key = os.getenv("VAPID_PUBLIC_KEY", "").strip()
    if not private_key or not subject or not public_key:
        return None
    return private_key, subject, public_key


def _db():
    config = _supabase_config()
    if not config:
        raise RuntimeError("Supabase belum dikonfigurasi.")
    url, key, _ = config
    return url, key


def _request(method, table, **kwargs):
    url, key = _db()
    response = requests.request(
        method, f"{url}/rest/v1/{table}",
        headers=_supabase_headers(key, kwargs.pop("prefer", None)),
        timeout=12, **kwargs
    )
    _check_supabase_response(response, f"{method} {table}")
    return response


def get_public_vapid_key():
    config = _push_config()
    return config[2] if config else None


def save_subscription(subscription, preferences=None):
    if not isinstance(subscription, dict):
        raise ValueError("Data langganan tidak valid.")
    endpoint = str(subscription.get("endpoint") or "").strip()
    keys = subscription.get("keys") or {}
    p256dh, auth = str(keys.get("p256dh") or ""), str(keys.get("auth") or "")
    if not endpoint.startswith("https://") or not p256dh or not auth:
        raise ValueError("Endpoint atau kunci push tidak lengkap.")
    prefs = preferences if isinstance(preferences, dict) else {}
    row = {
        "endpoint": endpoint,
        "subscription": subscription,
        "pref_1day": bool(prefs.get("1day", True)),
        "pref_1hour": bool(prefs.get("1hour", True)),
        "pref_kickoff": bool(prefs.get("kickoff", True)),
        "pref_final": bool(prefs.get("final", True)),
        "pref_change": bool(prefs.get("change", True)),
        "active": True,
        "updated_at": datetime.now(JAKARTA).isoformat(),
    }
    _request("POST", SUBSCRIPTIONS_TABLE, params={"on_conflict": "endpoint"},
             json=[row], prefer="resolution=merge-duplicates,return=minimal")
    return True


def remove_subscription(endpoint):
    if not str(endpoint or "").startswith("https://"):
        raise ValueError("Endpoint tidak valid.")
    _request("PATCH", SUBSCRIPTIONS_TABLE,
             params={"endpoint": f"eq.{endpoint}"},
             json={"active": False, "updated_at": datetime.now(JAKARTA).isoformat()},
             prefer="return=minimal")
    return True


def update_preferences(endpoint, preferences):
    if not str(endpoint or "").startswith("https://") or not isinstance(preferences, dict):
        raise ValueError("Data preferensi tidak valid.")
    mapping = {
        "1day": "pref_1day", "1hour": "pref_1hour", "kickoff": "pref_kickoff",
        "final": "pref_final", "change": "pref_change",
    }
    row = {column: bool(preferences[key]) for key, column in mapping.items() if key in preferences}
    row["updated_at"] = datetime.now(JAKARTA).isoformat()
    _request("PATCH", SUBSCRIPTIONS_TABLE, params={"endpoint": f"eq.{endpoint}"},
             json=row, prefer="return=minimal")
    return True


def _subscriptions():
    response = _request("GET", SUBSCRIPTIONS_TABLE,
                        params={"select": "endpoint,subscription,pref_1day,pref_1hour,pref_kickoff,pref_final,pref_change",
                                "active": "eq.true", "limit": "5000"})
    return response.json() if response.content else []


def _log_exists(event_key):
    response = _request("GET", LOGS_TABLE,
                        params={"select": "id,status", "event_key": f"eq.{event_key}", "limit": "1"})
    rows = response.json() if response.content else []
    return rows[0] if rows else None


def _record_log(event_key, match_url, event_type, status, detail=""):
    row = {"event_key": event_key, "match_url": match_url, "event_type": event_type,
           "status": status, "detail": detail[:500]}
    _request("POST", LOGS_TABLE, params={"on_conflict": "event_key"},
             json=[row], prefer="resolution=merge-duplicates,return=minimal")


def _send(subscription, payload):
    from pywebpush import WebPushException, webpush
    private_key, subject, _ = _push_config()
    try:
        webpush(subscription_info=subscription, data=json.dumps(payload, ensure_ascii=False),
                vapid_private_key=private_key, vapid_claims={"sub": subject}, ttl=3600)
        return True, ""
    except WebPushException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in (404, 410):
            return False, "expired"
        return False, str(exc)[:450]
    except Exception as exc:
        return False, str(exc)[:450]


def _deliver(match, event_type, title, body, event_suffix):
    config = _push_config()
    if not config:
        return {"sent": 0, "skipped": "VAPID belum dikonfigurasi."}
    match_url = match.get("match_url") or ""
    event_key = f"{match_url}|{event_type}|{event_suffix}"
    existing = _log_exists(event_key)
    if existing and existing.get("status") == "sent":
        return {"sent": 0, "duplicate": True}
    payload = {"title": title, "body": body, "url": "/jadwal",
               "tag": f"persibo-{event_type}-{abs(hash(event_key))}"}
    sent = 0
    attempted = 0
    failed = 0
    error_samples = []
    pref = {"1day": "pref_1day", "1hour": "pref_1hour", "kickoff": "pref_kickoff",
            "final": "pref_final", "change": "pref_change"}[event_type]
    for row in _subscriptions():
        if not row.get(pref, True):
            continue
        attempted += 1
        ok, error = _send(row.get("subscription") or {}, payload)
        if ok:
            sent += 1
        else:
            failed += 1
            if error and len(error_samples) < 3:
                error_samples.append(str(error)[:120])
            if error == "expired":
                _request("PATCH", SUBSCRIPTIONS_TABLE,
                         params={"endpoint": f"eq.{row.get('endpoint')}"},
                         json={"active": False}, prefer="return=minimal")
    status = "sent" if sent else ("failed" if attempted else "no_recipients")
    detail = f"attempted={attempted}; sent={sent}; failed={failed}"
    if error_samples:
        detail += "; errors=" + " | ".join(error_samples)
    _record_log(event_key, match_url, event_type, status, detail)
    return {"sent": sent, "attempted": attempted, "failed": failed, "status": status}


def _kickoff(match):
    date_iso, clock = match.get("date_iso"), (match.get("time") or "").strip()[:5]
    if not date_iso or not clock:
        return None
    try:
        return datetime.strptime(f"{date_iso} {clock}", "%Y-%m-%d %H:%M").replace(tzinfo=JAKARTA)
    except ValueError:
        return None


def process_match_notifications(matches, previous_by_url=None, now=None):
    """Send due reminders and change/final events; called after fixture sync."""
    now = now or datetime.now(JAKARTA)
    previous_by_url = previous_by_url or {}
    output = []
    for match in matches or []:
        url = match.get("match_url") or ""
        if not url:
            continue
        previous = previous_by_url.get(url) or {}
        current_kickoff = _kickoff(match)
        old_kickoff = _kickoff(previous)
        # Notify only meaningful changes to already-known fixtures.
        if previous:
            changed = any((previous.get(k) or "") != (match.get(k) or "")
                          for k in ("date_iso", "time"))
            if changed and (previous.get("date_iso") or previous.get("time")):
                output.append(_deliver(match, "change", "JADWAL PERSIBO BERUBAH",
                    f"{match.get('home')} vs {match.get('away')}: jadwal terbaru {match.get('date')} "
                    f"{match.get('time') or '(jam belum tersedia)'} WIB.", 
                    f"{previous.get('date_iso')}:{previous.get('time')}->{match.get('date_iso')}:{match.get('time')}"))
            if (previous.get("status") or "").lower() != "selesai" and \
               (match.get("status") or "").lower() == "selesai" and match.get("score"):
                output.append(_deliver(match, "final", "HASIL AKHIR PERSIBO",
                    f"{match.get('home')} {match.get('score')} {match.get('away')} · FULL TIME",
                    match.get("score")))
        if current_kickoff and (match.get("status") or "").lower() not in ("selesai", "dibatalkan"):
            delta = current_kickoff - now
            for event_type, target in (("1day", timedelta(days=1)), ("1hour", timedelta(hours=1)), ("kickoff", timedelta(0))):
                # 15-minute polling window tolerates GitHub schedule jitter.
                if abs(delta - target) <= timedelta(minutes=15):
                    if event_type == "1day" and abs(delta - target) <= timedelta(minutes=15):
                        output.append(_deliver(match, event_type, "BESOK PERSIBO BERMAIN",
                            f"{match.get('home')} vs {match.get('away')} besok pukul {match.get('time')} WIB.",
                            current_kickoff.isoformat()))
                    elif event_type == "1hour" and abs(delta - target) <= timedelta(minutes=15):
                        output.append(_deliver(match, event_type, "1 JAM MENUJU KICK-OFF",
                            f"{match.get('home')} vs {match.get('away')} pukul {match.get('time')} WIB.",
                            current_kickoff.isoformat()))
                    elif event_type == "kickoff" and abs(delta) <= timedelta(minutes=15):
                        output.append(_deliver(match, event_type, "KICK-OFF PERSIBO SEBENTAR LAGI",
                            f"{match.get('home')} vs {match.get('away')} · Kick-off {match.get('time')} WIB.",
                            current_kickoff.isoformat()))
    return output
