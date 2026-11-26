from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from stay_agent.product.models import TripBrief


def _payload(**overrides):
    today = date.today()
    data = {
        "city": "上海",
        "checkin": (today + timedelta(days=10)).isoformat(),
        "checkout": (today + timedelta(days=12)).isoformat(),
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
    today = date.today()
    past = (today - timedelta(days=1)).isoformat()
    with pytest.raises(ValidationError, match="checkin"):
        TripBrief.model_validate(_payload(checkin=past))


def test_rejects_checkin_beyond_60_days():
    today = date.today()
    far = (today + timedelta(days=61)).isoformat()
    with pytest.raises(ValidationError, match="60 days"):
        TripBrief.model_validate(_payload(checkin=far))


def test_rejects_checkout_before_checkin():
    today = date.today()
    same = (today + timedelta(days=10)).isoformat()
    with pytest.raises(ValidationError, match="checkout"):
        TripBrief.model_validate(_payload(checkout=same))


@pytest.mark.parametrize("budget", [99.99, 10000.01])
def test_rejects_budget_out_of_range(budget):
    with pytest.raises(ValidationError):
        TripBrief.model_validate(_payload(budget_per_night=budget))


def test_rejects_unknown_party():
    with pytest.raises(ValidationError, match="unsupported party"):
        TripBrief.model_validate(_payload(party="团建"))


def test_rejects_unknown_preference():
    with pytest.raises(ValidationError, match="unsupported preferences"):
        TripBrief.model_validate(_payload(preferences=["看海"]))


def test_rejects_long_origin():
    with pytest.raises(ValidationError, match="origin"):
        TripBrief.model_validate(_payload(origin="x" * 101))


def test_accepts_boundary_values():
    today = date.today()
    payload = _payload(
        checkin=(today + timedelta(days=59)).isoformat(),
        checkout=(today + timedelta(days=60)).isoformat(),
        budget_per_night=100,
        origin="x" * 100,
    )
    brief = TripBrief.model_validate(payload)
    assert brief.budget_per_night == 100
    assert brief.origin == "x" * 100

    top = TripBrief.model_validate(_payload(budget_per_night=10000))
    assert top.budget_per_night == 10000


def test_accepts_injected_today_context():
    payload = _payload(checkin="2027-01-10", checkout="2027-01-12")
    brief = TripBrief.model_validate(payload, context={"today": date(2027, 1, 1)})
    assert brief.checkin == date(2027, 1, 10)


def test_rejects_checkout_beyond_60_days():
    today = date.today()
    far = (today + timedelta(days=61)).isoformat()
    with pytest.raises(ValidationError, match="checkout"):
        TripBrief.model_validate(_payload(checkout=far))
