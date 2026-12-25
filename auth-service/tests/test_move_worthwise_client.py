"""Moving the live WorthWise client to CountPanda keeps every sign-in address and changes only what it must."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

from move_worthwise_client import NEW_CALLBACK, NEW_NAME, NEW_WEBHOOK, moved, select_app  # noqa: E402

LIVE = {
    "app_name": "WorthWise",
    "redirect_uris": ["http://localhost:5175/callback", "http://127.0.0.1:5175/callback", "https://worthwise.marketmantra.tech/callback"],
    "webhook_url": "https://worthwise.marketmantra.tech/webhooks/authyantra",
}
OLD = {"app_name": "worthwise", "redirect_uris": ["https://worthwise.marketmantra.tech/"], "webhook_url": None}


def test_values_are_the_new_addresses():
    assert NEW_CALLBACK == "https://countpanda.com/callback"
    assert NEW_WEBHOOK == "https://countpanda.com/webhooks/authyantra"
    assert NEW_NAME == "CountPanda"


def test_adds_the_new_callback_and_keeps_the_old_ones():
    out = moved(LIVE)
    assert out["redirect_uris"] == LIVE["redirect_uris"] + [NEW_CALLBACK]
    assert out["webhook_url"] == NEW_WEBHOOK
    assert out["app_name"] == NEW_NAME


def test_running_twice_changes_nothing_more():
    once = moved(LIVE)
    assert moved(once) == once


def test_does_not_change_its_input():
    before = {k: (list(v) if isinstance(v, list) else v) for k, v in LIVE.items()}
    moved(LIVE)
    assert LIVE == before


def test_picks_the_live_app_by_its_exact_name():
    assert select_app([OLD, LIVE]) is LIVE
    assert select_app([OLD, moved(LIVE)])["app_name"] == "CountPanda"


def test_refuses_when_no_or_several_apps_match():
    import pytest

    with pytest.raises(LookupError):
        select_app([OLD])
    with pytest.raises(LookupError):
        select_app([LIVE, dict(LIVE)])
