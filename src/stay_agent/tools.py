from __future__ import annotations

import csv
import json
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from .models import ToolCall, ToolResult
from .sources import SourceBundle, SyntheticContext

SIDE_EFFECT_TOOLS = {"export_csv"}

_FAULT_MESSAGES = {
    "timeout": "injected fault: timeout (no response within 30s)",
    "http_500": "injected fault: http_500 (500 Internal Server Error)",
    "response_lost": "injected fault: response_lost (connection closed before response)",
}
_BEFORE_FAULTS = {"timeout", "http_500"}


def _tool(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


TOOL_SCHEMAS = [
    _tool(
        "search_hotels",
        "Search hotels in a Shenzhen district for a date range. Read-only. "
        "Returns the cheapest available room per hotel, filtered by max nightly price and rating.",
        {
            "district": {"type": "string", "description": "深圳行政区，例如 南山区"},
            "checkin": {"type": "string", "description": "YYYY-MM-DD"},
            "checkout": {"type": "string", "description": "YYYY-MM-DD"},
            "max_price": {"type": "number", "description": "每晚最高价，人民币"},
            "min_rating": {"type": "number", "description": "最低评分，0-5"},
            "brand": {"type": "string", "description": "品牌关键词，可选"},
            "limit": {"type": "integer", "description": "最多返回几家，默认 5"},
        },
        ["district", "checkin", "checkout"],
    ),
    _tool(
        "find_hotel",
        "Find a hotel by partial name match, optionally within a district. Read-only. "
        "Use this when the user names a hotel instead of a district; it returns hotel_id "
        "even when the hotel has no available room.",
        {
            "name": {"type": "string", "description": "酒店名称或部分名称"},
            "district": {"type": "string", "description": "深圳行政区，可选"},
        },
        ["name"],
    ),
    _tool(
        "get_room_types",
        "List room types and nightly prices for one hotel in a date range. Read-only.",
        {
            "hotel_id": {"type": "string"},
            "checkin": {"type": "string", "description": "YYYY-MM-DD"},
            "checkout": {"type": "string", "description": "YYYY-MM-DD"},
        },
        ["hotel_id", "checkin", "checkout"],
    ),
    _tool(
        "get_price_history",
        "Return recent price points for a hotel room type. Read-only.",
        {
            "hotel_id": {"type": "string"},
            "room_type": {"type": "string"},
            "days": {"type": "integer", "description": "默认 14，最大 30"},
            "end_date": {"type": "string", "description": "YYYY-MM-DD，默认数据库最新日期"},
        },
        ["hotel_id", "room_type"],
    ),
    _tool(
        "compare_prices",
        "Compare the cheapest current offer of multiple hotels with their recent average price. Read-only.",
        {
            "hotel_ids": {"type": "array", "items": {"type": "string"}},
            "checkin": {"type": "string", "description": "YYYY-MM-DD"},
            "checkout": {"type": "string", "description": "YYYY-MM-DD"},
        },
        ["hotel_ids", "checkin", "checkout"],
    ),
    _tool(
        "export_csv",
        "Export rows to a CSV file inside the sandboxed outputs/ directory. "
        "This is the only tool with a side effect and cannot write outside outputs/.",
        {
            "rows": {"type": "array", "items": {"type": "object"}},
            "filename": {"type": "string", "description": "默认 hotels.csv"},
        },
        ["rows"],
    ),
    _tool(
        "get_weather",
        "Get the daily weather forecast for a Shenzhen district over a stay's date range. Read-only. "
        "Returns condition, min/max temperature and precipitation per day.",
        {
            "district": {"type": "string", "description": "深圳行政区，例如 南山区"},
            "checkin": {"type": "string", "description": "YYYY-MM-DD"},
            "checkout": {"type": "string", "description": "YYYY-MM-DD"},
        },
        ["district", "checkin", "checkout"],
    ),
    _tool(
        "get_traffic",
        "Estimate traffic and travel time for a Shenzhen district, optionally for an origin/destination pair. "
        "Read-only. Returns distance, duration and congestion level.",
        {
            "district": {"type": "string", "description": "深圳行政区，例如 南山区"},
            "origin": {"type": "string", "description": "起点，可选"},
            "destination": {"type": "string", "description": "终点，可选"},
            "depart_at": {"type": "string", "description": "出发时间 ISO8601，可选"},
        },
        ["district"],
    ),
    _tool(
        "search_events",
        "Search exhibitions, concerts and other events in Shenzhen for a date range. Read-only. "
        "Coverage is city-level (Google Events); district is a hint and per-event district is best-effort. "
        "Use this to tell the user what is happening in the city during the stay.",
        {
            "district": {"type": "string", "description": "深圳行政区，例如 南山区"},
            "start": {"type": "string", "description": "YYYY-MM-DD"},
            "end": {"type": "string", "description": "YYYY-MM-DD"},
            "category": {"type": "string", "description": "分类关键词，可选，例如 展览"},
        },
        ["district", "start", "end"],
    ),
]


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid date: {value!r}, expected YYYY-MM-DD") from exc


def _stay_dates(checkin: str, checkout: str) -> list[date]:
    start = _parse_date(checkin)
    end = _parse_date(checkout)
    if end <= start:
        raise ValueError("checkout must be after checkin")
    nights = (end - start).days
    if nights > 30:
        raise ValueError("stay too long: max 30 nights")
    return [start + timedelta(days=i) for i in range(nights)]


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {k: row[k] for k in row.keys()}


class ToolRegistry:
    """Read-only tools plus a sandboxed CSV exporter."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        output_dir: Path | str,
        faults: dict[str, str] | None = None,
        sources: SourceBundle | None = None,
        context_path: Path | str | None = None,
    ) -> None:
        self.conn = conn
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.faults = faults or {}
        self.sources = sources
        self.mode = sources.mode if sources is not None else "synthetic"
        self.context = SyntheticContext(context_path)
        self._fault_cursor: dict[str, int] = {}
        self.handlers: dict[str, Callable[[dict[str, Any]], Any]] = {
            "search_hotels": self.search_hotels,
            "find_hotel": self.find_hotel,
            "get_room_types": self.get_room_types,
            "get_price_history": self.get_price_history,
            "compare_prices": self.compare_prices,
            "export_csv": self.export_csv,
            "get_weather": self.get_weather,
            "get_traffic": self.get_traffic,
            "search_events": self.search_events,
        }

    @property
    def schemas(self) -> list[dict[str, Any]]:
        return TOOL_SCHEMAS

    def _next_fault(self, tool_name: str) -> str | None:
        fault = self.faults.get(tool_name)
        if fault is None:
            return None
        if isinstance(fault, str):
            return fault
        cursor = self._fault_cursor.get(tool_name, 0)
        self._fault_cursor[tool_name] = cursor + 1
        if cursor >= len(fault):
            return None
        mode = fault[cursor]
        return None if mode == "ok" else mode

    def call(self, call: ToolCall) -> ToolResult:
        mode = self._next_fault(call.name)
        if mode in _BEFORE_FAULTS:
            return ToolResult(
                tool_call_id=call.id,
                name=call.name,
                ok=False,
                error=_FAULT_MESSAGES[mode],
            )
        if mode is not None and mode not in _FAULT_MESSAGES:
            return ToolResult(
                tool_call_id=call.id,
                name=call.name,
                ok=False,
                error=f"injected fault: {mode}",
            )

        handler = self.handlers.get(call.name)
        if handler is None:
            return ToolResult(
                tool_call_id=call.id,
                name=call.name,
                ok=False,
                error=f"unknown tool: {call.name}",
            )
        try:
            data = handler(call.arguments or {})
        except Exception as exc:  # noqa: BLE001 - the agent must see tool errors
            return ToolResult(tool_call_id=call.id, name=call.name, ok=False, error=str(exc))

        if mode == "response_lost":
            return ToolResult(
                tool_call_id=call.id,
                name=call.name,
                ok=False,
                error=_FAULT_MESSAGES[mode],
            )
        return ToolResult(tool_call_id=call.id, name=call.name, ok=True, content=data)

    def data_coverage(self) -> tuple[str | None, str | None]:
        row = self.conn.execute(
            "SELECT MIN(date) AS start, MAX(date) AS end FROM price_history"
        ).fetchone()
        if row is None:
            return (None, None)
        return (row["start"], row["end"])

    def find_hotel(self, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name", "")).strip()
        if not name:
            raise ValueError("name is required")
        district = str(args.get("district", "")).strip()
        if self.sources is not None and self.sources.hotels is not None:
            return self.sources.hotels.find(name, district or None)
        sql = (
            "SELECT id, name, district, brand, rating, address "
            "FROM hotels WHERE name LIKE ?"
        )
        params: list[Any] = [f"%{name}%"]
        if district:
            sql += " AND district = ?"
            params.append(district)
        sql += " ORDER BY rating DESC, id"
        rows = self.conn.execute(sql, params).fetchall()
        hotels = [_row_to_dict(row) for row in rows]
        return {
            "query": name,
            "district": district or None,
            "count": len(hotels),
            "hotels": hotels,
        }

    def search_hotels(self, args: dict[str, Any]) -> dict[str, Any]:
        district = str(args.get("district", "")).strip()
        if not district:
            raise ValueError("district is required")
        nights = _stay_dates(args["checkin"], args["checkout"])
        limit = max(1, min(int(args.get("limit", 5)), 20))
        if self.sources is not None and self.sources.hotels is not None:
            return self.sources.hotels.search(
                district=district,
                checkin=args["checkin"],
                checkout=args["checkout"],
                max_price=args.get("max_price"),
                min_rating=args.get("min_rating"),
                brand=str(args.get("brand", "")).strip() or None,
                limit=limit,
            )

        rows = self.conn.execute(
            """
            WITH available_rooms AS (
                SELECT h.id, h.name, h.district, h.brand, h.rating,
                       rt.name AS room_type, rt.breakfast, rt.cancelable,
                       MIN(p.price) AS price
                FROM hotels h
                JOIN room_types rt ON rt.hotel_id = h.id
                JOIN price_history p ON p.hotel_id = h.id AND p.room_type = rt.name
                WHERE h.district = ? AND p.date >= ? AND p.date < ? AND p.available = 1
                GROUP BY h.id, rt.name
                HAVING COUNT(DISTINCT p.date) = ?
            ),
            ranked AS (
                SELECT *, ROW_NUMBER() OVER (PARTITION BY id ORDER BY price ASC) AS rn
                FROM available_rooms
            )
            SELECT id, name, district, brand, rating, room_type, breakfast, cancelable, price
            FROM ranked
            WHERE rn = 1
            ORDER BY price ASC
            """,
            (district, args["checkin"], args["checkout"], len(nights)),
        ).fetchall()

        offers = [_row_to_dict(r) for r in rows]
        max_price = args.get("max_price")
        min_rating = args.get("min_rating")
        brand = str(args.get("brand", "")).strip()
        if max_price is not None:
            offers = [o for o in offers if o["price"] <= float(max_price)]
        if min_rating is not None:
            offers = [o for o in offers if o["rating"] >= float(min_rating)]
        if brand:
            offers = [o for o in offers if brand in o["brand"] or brand in o["name"]]

        return {
            "district": district,
            "checkin": args["checkin"],
            "checkout": args["checkout"],
            "nights": len(nights),
            "count": len(offers),
            "offers": offers[:limit],
            "note": "Prices are nightly minimums from the local synthetic database.",
        }

    def get_room_types(self, args: dict[str, Any]) -> dict[str, Any]:
        hotel_id = str(args["hotel_id"])
        nights = _stay_dates(args["checkin"], args["checkout"])
        if self.sources is not None and self.sources.hotels is not None:
            return self.sources.hotels.room_types(
                hotel_id, args["checkin"], args["checkout"]
            )
        rows = self.conn.execute(
            """
            SELECT rt.name, rt.breakfast, rt.cancelable, p.date, p.price, p.available
            FROM room_types rt
            JOIN price_history p ON p.hotel_id = rt.hotel_id AND p.room_type = rt.name
            WHERE rt.hotel_id = ? AND p.date >= ? AND p.date < ?
            ORDER BY rt.name, p.date
            """,
            (hotel_id, args["checkin"], args["checkout"]),
        ).fetchall()
        grouped: dict[str, dict[str, Any]] = {}
        for row in rows:
            item = grouped.setdefault(
                row["name"],
                {
                    "room_type": row["name"],
                    "breakfast": bool(row["breakfast"]),
                    "cancelable": bool(row["cancelable"]),
                    "prices": [],
                    "available_all": True,
                },
            )
            item["prices"].append({"date": row["date"], "price": row["price"], "available": bool(row["available"])})
            if not row["available"]:
                item["available_all"] = False

        result = []
        for item in grouped.values():
            prices = [p["price"] for p in item["prices"]]
            result.append(
                {
                    "room_type": item["room_type"],
                    "breakfast": item["breakfast"],
                    "cancelable": item["cancelable"],
                    "available_all": item["available_all"] and len(prices) == len(nights),
                    "total": round(sum(prices), 2),
                    "avg_price": round(sum(prices) / len(prices), 2) if prices else None,
                    "nights": len(prices),
                }
            )
        return {"hotel_id": hotel_id, "checkin": args["checkin"], "checkout": args["checkout"], "room_types": result}

    def get_price_history(self, args: dict[str, Any]) -> dict[str, Any]:
        hotel_id = str(args["hotel_id"])
        room_type = str(args["room_type"])
        days = max(1, min(int(args.get("days", 14)), 30))
        end_date = args.get("end_date")
        if self.sources is not None and self.sources.hotels is not None:
            return self.sources.hotels.price_history(
                hotel_id, room_type, days, end_date
            )
        if end_date:
            end = _parse_date(end_date)
        else:
            row = self.conn.execute("SELECT MAX(date) AS d FROM price_history").fetchone()
            end = _parse_date(row["d"]) if row and row["d"] else date.today()
        start = end - timedelta(days=days - 1)

        rows = self.conn.execute(
            """
            SELECT date, price, available
            FROM price_history
            WHERE hotel_id = ? AND room_type = ? AND date >= ? AND date <= ?
            ORDER BY date
            """,
            (hotel_id, room_type, start.isoformat(), end.isoformat()),
        ).fetchall()
        points = [
            {"date": r["date"], "price": r["price"], "available": bool(r["available"])}
            for r in rows
        ]
        if not points:
            raise ValueError(f"no price history for {hotel_id}/{room_type}")
        prices = [p["price"] for p in points]
        first, last = prices[0], prices[-1]
        return {
            "hotel_id": hotel_id,
            "room_type": room_type,
            "days": len(points),
            "points": points,
            "min": min(prices),
            "max": max(prices),
            "avg": round(sum(prices) / len(prices), 2),
            "delta": round(last - first, 2),
        }

    def compare_prices(self, args: dict[str, Any]) -> dict[str, Any]:
        hotel_ids = [str(x) for x in args.get("hotel_ids", [])]
        if not hotel_ids:
            raise ValueError("hotel_ids is required")
        nights = _stay_dates(args["checkin"], args["checkout"])
        if self.sources is not None and self.sources.hotels is not None:
            return self.sources.hotels.compare(
                hotel_ids, args["checkin"], args["checkout"]
            )
        result = []
        for hotel_id in hotel_ids[:10]:
            rows = self.conn.execute(
                """
                SELECT MIN(p.price) AS price, rt.name AS room_type
                FROM room_types rt
                JOIN price_history p ON p.hotel_id = rt.hotel_id AND p.room_type = rt.name
                WHERE rt.hotel_id = ? AND p.date >= ? AND p.date < ? AND p.available = 1
                GROUP BY rt.name
                HAVING COUNT(DISTINCT p.date) = ?
                ORDER BY price ASC
                LIMIT 1
                """,
                (hotel_id, args["checkin"], args["checkout"], len(nights)),
            ).fetchone()
            if rows is None:
                result.append({"hotel_id": hotel_id, "available": False})
                continue
            history = self.conn.execute(
                """
                SELECT AVG(price) AS avg
                FROM price_history
                WHERE hotel_id = ? AND room_type = ?
                """,
                (hotel_id, rows["room_type"]),
            ).fetchone()
            avg = round(history["avg"], 2) if history and history["avg"] is not None else None
            current = rows["price"]
            result.append(
                {
                    "hotel_id": hotel_id,
                    "available": True,
                    "room_type": rows["room_type"],
                    "current_price": current,
                    "history_avg": avg,
                    "delta_vs_avg": round(current - avg, 2) if avg is not None else None,
                    "delta_pct": round((current - avg) / avg * 100, 1) if avg else None,
                }
            )
        return {"checkin": args["checkin"], "checkout": args["checkout"], "hotels": result}

    def get_weather(self, args: dict[str, Any]) -> dict[str, Any]:
        district = str(args.get("district", "")).strip()
        if not district:
            raise ValueError("district is required")
        nights = _stay_dates(args["checkin"], args["checkout"])
        if self.sources is not None and self.sources.weather is not None:
            return self.sources.weather.forecast(
                district, args["checkin"], args["checkout"]
            )
        if self.mode != "synthetic":
            raise ValueError(f"weather source not configured for mode={self.mode}")
        return self.context.weather(district, [day.isoformat() for day in nights])

    def get_traffic(self, args: dict[str, Any]) -> dict[str, Any]:
        district = str(args.get("district", "")).strip()
        if not district:
            raise ValueError("district is required")
        origin = str(args.get("origin", "")).strip() or None
        destination = str(args.get("destination", "")).strip() or None
        depart_at = args.get("depart_at")
        if depart_at:
            try:
                datetime.fromisoformat(str(depart_at))
            except ValueError as exc:
                raise ValueError(f"invalid depart_at: {depart_at!r}") from exc
            depart_at = str(depart_at)
        if self.sources is not None and self.sources.traffic is not None:
            return self.sources.traffic.route(
                district, origin, destination, depart_at
            )
        if self.mode != "synthetic":
            raise ValueError(f"traffic source not configured for mode={self.mode}")
        return self.context.traffic(district, origin, destination, depart_at)

    def search_events(self, args: dict[str, Any]) -> dict[str, Any]:
        district = str(args.get("district", "")).strip()
        if not district:
            raise ValueError("district is required")
        start = _parse_date(args["start"])
        end = _parse_date(args["end"])
        if end < start:
            raise ValueError("end must be on or after start")
        if (end - start).days > 60:
            raise ValueError("event window too long: max 60 days")
        category = str(args.get("category", "")).strip() or None
        if self.sources is not None and self.sources.events is not None:
            return self.sources.events.search(
                district, start.isoformat(), end.isoformat(), category
            )
        if self.mode != "synthetic":
            raise ValueError(f"events source not configured for mode={self.mode}")
        return self.context.events(
            district, start.isoformat(), end.isoformat(), category
        )

    def export_csv(self, args: dict[str, Any]) -> dict[str, Any]:
        rows = args.get("rows")
        if not isinstance(rows, list) or not rows:
            raise ValueError("rows must be a non-empty list")
        if not all(isinstance(r, dict) for r in rows):
            raise ValueError("each row must be an object")
        filename = str(args.get("filename", "hotels.csv")).strip() or "hotels.csv"
        filename = Path(filename).name
        if filename in {".", ".."} or filename.startswith("."):
            raise ValueError("invalid filename")
        if not filename.lower().endswith(".csv"):
            filename += ".csv"
        if re.search(r"[\\/]", filename):
            raise ValueError("filename must not contain path separators")
        path = self.output_dir / filename
        path = path.resolve()
        if self.output_dir.resolve() not in path.parents:
            raise ValueError("cannot write outside outputs/")
        fieldnames: list[str] = []
        for row in rows:
            for key in row:
                if key not in fieldnames:
                    fieldnames.append(key)
        with path.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
        return {"path": str(path), "rows": len(rows), "columns": fieldnames}

    def export_json(self, args: dict[str, Any]) -> dict[str, Any]:
        """Debug helper, not exposed to the model."""
        return {"ok": True, "data": args}
