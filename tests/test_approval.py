from datetime import datetime, timezone

from tradebot.approval import is_daytime, needs_permission
from tradebot.config import ApprovalConfig


def test_london_daytime_handles_bst_and_gmt():
    cfg = ApprovalConfig(day_start="08:00", day_end="22:00")
    # Winter (GMT): 07:30 UTC = 07:30 London -> night
    assert not is_daytime(cfg, datetime(2026, 12, 14, 7, 30, tzinfo=timezone.utc))
    # Summer (BST): 07:30 UTC = 08:30 London -> day
    assert is_daytime(cfg, datetime(2026, 7, 14, 7, 30, tzinfo=timezone.utc))
    assert not is_daytime(cfg, datetime(2026, 12, 14, 22, 0, tzinfo=timezone.utc))


def test_needs_permission():
    day = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    night = datetime(2026, 12, 14, 2, 0, tzinfo=timezone.utc)
    cfg = ApprovalConfig()
    assert needs_permission(cfg, day) is False  # fully automatic by default
    cfg.ask_during_day = True
    assert needs_permission(cfg, day) is True
    assert needs_permission(cfg, night) is False
    cfg.trade_at_night = False
    assert needs_permission(cfg, night) is None
