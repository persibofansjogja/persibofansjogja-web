from datetime import datetime
from zoneinfo import ZoneInfo

from website.services import push_notifications

JAKARTA = ZoneInfo("Asia/Jakarta")


def test_manual_effective_kickoff_triggers_one_hour_notification(monkeypatch):
    sent = []
    monkeypatch.setattr(push_notifications, "_deliver", lambda *args, **kwargs: sent.append(args) or {"event_type": args[1], "sent": 1})
    match = {
        "match_url": "https://ileague.id/result/detail/example",
        "date_iso": "2026-11-30",
        "time": "10:03",
        "home": "PERSIBO BOJONEGORO",
        "away": "GRESIK UNITED FC",
        "status": "Terjadwal",
    }
    now = datetime(2026, 11, 30, 9, 3, tzinfo=JAKARTA)

    result = push_notifications.process_match_notifications([match], now=now)

    assert len(result) == 1
    assert result[0]["sent"] == 1
    assert sent[0][1] == "1hour"


def test_one_hour_notification_window_accepts_scheduler_jitter(monkeypatch):
    sent = []
    monkeypatch.setattr(push_notifications, "_deliver", lambda *args, **kwargs: sent.append(args) or {"event_type": args[1], "sent": 1})
    match = {
        "match_url": "https://ileague.id/result/detail/example",
        "date_iso": "2026-11-30",
        "time": "10:03",
        "home": "PERSIBO BOJONEGORO",
        "away": "GRESIK UNITED FC",
        "status": "Terjadwal",
    }

    # 09:15 is 12 minutes after the ideal 09:03 H-1 reminder time.
    result = push_notifications.process_match_notifications(
        [match], now=datetime(2026, 11, 30, 9, 15, tzinfo=JAKARTA)
    )

    assert any(item["event_type"] == "1hour" for item in result)
    assert any(call[1] == "1hour" for call in sent)


def test_no_notification_outside_one_hour_window(monkeypatch):
    sent = []
    monkeypatch.setattr(push_notifications, "_deliver", lambda *args, **kwargs: sent.append(args) or {"event_type": args[1], "sent": 1})
    match = {
        "match_url": "https://ileague.id/result/detail/example",
        "date_iso": "2026-11-30",
        "time": "10:03",
        "home": "PERSIBO BOJONEGORO",
        "away": "GRESIK UNITED FC",
        "status": "Terjadwal",
    }

    push_notifications.process_match_notifications(
        [match], now=datetime(2026, 11, 30, 9, 30, tzinfo=JAKARTA)
    )

    assert not sent


def test_manual_schedule_is_used_for_notification_after_sync(monkeypatch):
    from website.services import fixtures

    scraped = {
        "match_url": "https://ileague.id/result/detail/example",
        "date_iso": "2026-11-30", "time": "15:00",
        "home": "PERSIBO BOJONEGORO", "away": "GRESIK UNITED FC",
        "status": "Terjadwal", "raw": "PERSIBO BOJONEGORO vs GRESIK UNITED FC",
    }
    manual = dict(scraped, time="10:03", manual_override=True, source="admin")
    captured = {}

    class Response:
        ok = True
        def json(self):
            return [{"match_url": scraped["match_url"]}]

    monkeypatch.setattr(fixtures, "_fetch_persibo_fixtures", lambda: {"matches": [scraped], "error": None})
    monkeypatch.setattr(fixtures, "_supabase_config", lambda: ("https://example.supabase.co", "secret", "fixtures"))
    monkeypatch.setattr(fixtures.requests, "get", lambda *a, **k: Response())
    monkeypatch.setattr(fixtures, "_save_fixtures", lambda matches: 0)
    monkeypatch.setattr(fixtures, "_load_saved_fixtures", lambda: {"matches": [manual]})
    monkeypatch.setattr(
        "website.services.push_notifications.process_match_notifications",
        lambda matches, previous_by_url=None: captured.update(matches=matches, previous=previous_by_url) or [],
    )

    result = fixtures.sync_persibo_fixtures()

    assert result["skipped_manual"] == 1
    assert captured["matches"][0]["time"] == "10:03"
    assert captured["matches"][0]["manual_override"] is True
