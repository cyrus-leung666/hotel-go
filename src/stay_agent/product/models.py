from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator

from .cities import get_city

PARTIES = ("独自", "情侣", "朋友", "带娃", "带老人")
PREFERENCES = ("位置优先", "安静", "含早", "近地铁", "高评分", "可取消")

PriceStatus = Literal["live", "cached", "stale", "unavailable"]
OfferPriceStatus = Literal["live", "cached", "stale"]


class TripBrief(BaseModel):
    city: str
    checkin: date
    checkout: date
    budget_per_night: float = Field(ge=100, le=10000)
    party: str = "独自"
    preferences: list[str] = Field(default_factory=list)
    origin: str | None = None
    notes: str = Field(default="", max_length=500)

    @field_validator("city")
    @classmethod
    def _validate_city(cls, value: str) -> str:
        get_city(value)
        return value

    @field_validator("party")
    @classmethod
    def _validate_party(cls, value: str) -> str:
        if value not in PARTIES:
            raise ValueError(f"unsupported party {value!r}; supported: {'、'.join(PARTIES)}")
        return value

    @field_validator("preferences")
    @classmethod
    def _validate_preferences(cls, value: list[str]) -> list[str]:
        unknown = [item for item in value if item not in PREFERENCES]
        if unknown:
            raise ValueError(f"unsupported preferences: {unknown}")
        return value

    @field_validator("origin")
    @classmethod
    def _validate_origin(cls, value: str | None) -> str | None:
        if value is not None and len(value) > 100:
            raise ValueError("origin too long (max 100 chars)")
        return value

    @model_validator(mode="after")
    def _validate_dates(self, info: ValidationInfo) -> "TripBrief":
        # The date window is a request-time rule; tests/replay can pin `today`
        # via TripBrief.model_validate(payload, context={"today": ...}).
        today = (info.context or {}).get("today")
        if not isinstance(today, date):
            today = date.today()
        lead_days = (self.checkin - today).days
        if lead_days < 0:
            raise ValueError("checkin must not be in the past")
        if lead_days > 60:
            raise ValueError("checkin must be within 60 days")
        if self.checkout <= self.checkin:
            raise ValueError("checkout must be after checkin")
        if (self.checkout - today).days > 60:
            raise ValueError("checkout must be within 60 days")
        return self


class HotelOffer(BaseModel):
    hotel_id: str
    name: str
    area: str = ""
    rating: float = Field(default=0.0, ge=0.0, le=5.0)
    review_count: int = Field(default=0, ge=0)
    price_cny: float = Field(gt=0)
    currency: str = "CNY"
    price_status: OfferPriceStatus = "live"
    fetched_at: str
    source: str
    link: str = ""
    address: str = ""
    lat: float | None = None
    lon: float | None = None
    breakfast: bool | None = None
    cancelable: bool | None = None


class WebResult(BaseModel):
    id: str
    title: str
    url: str
    snippet: str = ""
    summary: str = ""
    site_name: str = ""
    published_at: str = ""
    fetched_at: str
    query: str = ""


class CardHotel(BaseModel):
    hotel_id: str
    name: str
    area: str = ""
    rating: float = Field(default=0.0, ge=0.0, le=5.0)
    review_count: int = Field(default=0, ge=0)
    price_cny: float | None = None
    price_status: PriceStatus = "live"
    fetched_at: str
    price_source: str
    distance_to_anchor_km: float | None = None
    anchor: str | None = None
    breakfast: bool | None = None
    cancelable: bool | None = None
    reasons: list[str] = Field(default_factory=list)
    tradeoffs: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    booking_url: str


class DecisionCard(BaseModel):
    card_id: str
    share_id: str
    brief: TripBrief
    hotels: list[CardHotel]
    why_not: list[dict[str, str]] = Field(default_factory=list)
    context: dict[str, dict[str, Any]] = Field(default_factory=dict)
    recommendation: dict[str, str | None] = Field(default_factory=dict)
    sources: list[dict[str, Any]] = Field(default_factory=list)
    disclaimer: str
    generated_at: str
    model: str
    cost_cny: float = 0.0
