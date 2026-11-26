from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from stay_agent.product.models import TripBrief

TODAY = date.today()


def _payload(**overrides):
    data = {
        "city": "上海",
        "checkin": (TODAY + timedelta(days=10)).isoformat(),
        "checkout": (TODAY + timedelta(days=12)).isoformat(),
        "budget_per_night": 800,
        "party": "带老人",
        "preferences": ["安静", "含早"],
        "origin": "虹桥机场",
        "notes": "想去外滩",
    }
    data.update(overrides)
    return data


def test_valid_brief():
    brief = TripBrief.model_validate(_payload())
    assert brief.city == "上海"
    assert brief.budget_per_night == 800
    assert brief.preferences == ["安静", "含早"]


def test_rejects_unknown_city():
    with pytest.raises(ValidationError, match="unsupported city"):
        TripBrief.model_validate(_payload(city="北京"))


def test_rejects_past_checkin():
    past = (TODAY - timedelta(days=1)).isoformat()
    with pytest.raises(ValidationError, match="checkin"):
        TripBrief.model_validate(_payload(checkin=past))


def test_rejects_checkin_beyond_60_days():
    far = (TODAY + timedelta(days=61)).isoformat()
    with pytest.raises(ValidationError, match="60 days"):
        TripBrief.model_validate(_payload(checkin=far))


def test_rejects_checkout_before_checkin():
    same = (TODAY + timedelta(days=10)).isoformat()
    with pytest.raises(ValidationError, match="checkout"):
        TripBrief.model_validate(_payload(checkout=same))


def test_rejects_budget_out_of_range():
    with pytest.raises(ValidationError):
        TripBrief.model_validate(_payload(budget_per_night=50))


def test_rejects_unknown_party():
    with pytest.raises(ValidationError, match="unsupported party"):
        TripBrief.model_validate(_payload(party="团建"))


def test_rejects_unknown_preference():
    with pytest.raises(ValidationError, match="unsupported preferences"):
        TripBrief.model_validate(_payload(preferences=["看海"]))


def test_rejects_long_origin():
    with pytest.raises(ValidationError, match="origin"):
        TripBrief.model_validate(_payload(origin="x" * 101))
