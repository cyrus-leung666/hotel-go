from __future__ import annotations

import html
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from .models import CardHotel, DecisionCard

STATUS_LABELS = {
    "ready": "信息完整",
    "partial": "部分来源缺失",
    "failed": "无法生成",
}
STATUS_NOTES = {
    "ready": "",
    "partial": "部分可选来源缺失，卡片仍可用；缺口见下方说明。",
    "failed": "酒店价格不可用，无法生成完整卡片。",
}
PRICE_LABELS = {
    "live": "实时价",
    "cached": "缓存价",
    "stale": "可能过期",
    "unavailable": "价格暂不可用",
}
CONTEXT_LABELS = {"weather": "天气", "traffic": "交通", "events": "活动"}
CONTEXT_ORDER = ("weather", "traffic", "events")
SOURCE_KIND_LABELS = {
    "hotel": "酒店价格",
    "web": "攻略",
    "weather": "天气",
    "traffic": "交通",
    "events": "活动",
}
STEP_LABELS = {
    "hotels": "酒店价格",
    "weather": "天气",
    "traffic": "交通",
    "events": "活动",
    "synthesize": "AI 综合",
}


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _esc(value: Any) -> str:
    return html.escape(_text(value), quote=True)


def _fmt_time(value: Any) -> str:
    raw = _text(value).strip()
    if not raw:
        return ""
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return raw
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    try:
        parsed = parsed.astimezone(ZoneInfo("Asia/Shanghai"))
    except Exception:  # pragma: no cover - tzdata is present on supported hosts
        pass
    return parsed.strftime("%Y-%m-%d %H:%M")


def _safe_url(value: Any, base_url: str | None) -> str | None:
    url = _text(value).strip()
    if not url:
        return None
    if url.startswith(("https://", "http://")):
        return url
    if url.startswith("/") and base_url:
        return f"{base_url.rstrip('/')}{url}"
    return None


def _normalize_status(value: Any) -> str:
    status = _text(value).strip().lower()
    return status if status in STATUS_LABELS else "ready"


def _normalize_price_status(value: Any) -> str:
    status = _text(value).strip().lower()
    return status if status in PRICE_LABELS else "unavailable"


def _step_label(step: str) -> str:
    if step in STEP_LABELS:
        return STEP_LABELS[step]
    if step.startswith("page_"):
        return f"正文抽取 {step[5:]}"
    if step.startswith("web_"):
        return f"网页搜索 {step[4:]}"
    return step or "未知步骤"


def _masthead(status: str) -> str:
    return f"""
<header class="masthead">
  <div class="brand">STAY<span>行前酒店决策</span></div>
  <span class="status status-{status}">{STATUS_LABELS[status]}</span>
</header>"""


def _status_note(status: str) -> str:
    note = STATUS_NOTES[status]
    if not note:
        return ""
    return f'<p class="status-note status-note-{status}">{_esc(note)}</p>'


def _hero(card: DecisionCard) -> str:
    brief = card.brief
    nights = (brief.checkout - brief.checkin).days
    dates = f"{brief.checkin:%Y.%m.%d} — {brief.checkout:%Y.%m.%d}"
    return f"""
<section class="hero">
  <p class="kicker">{_esc(brief.city)} · TRIP DECISION CARD</p>
  <h1>{_esc(brief.city)} · 酒店决策卡</h1>
  <p class="hero-sub">{_esc(dates)} · {nights} 晚 · {_esc(brief.party)}</p>
</section>"""


def _brief_section(card: DecisionCard) -> str:
    brief = card.brief
    nights = (brief.checkout - brief.checkin).days
    stats = [("预算", f"¥{brief.budget_per_night:,.0f}/晚"), ("同行", brief.party)]
    if brief.origin:
        stats.append(("出发", brief.origin))
    else:
        stats.append(("晚数", f"{nights} 晚"))
    stats_html = "".join(
        f'<div class="stat"><span>{_esc(label)}</span><strong>{_esc(value)}</strong></div>'
        for label, value in stats
    )
    chips = "".join(f'<span class="chip">{_esc(item)}</span>' for item in brief.preferences)
    chips_html = f'<div class="chips">{chips}</div>' if chips else ""
    notes_html = f'<p class="brief-notes">{_esc(brief.notes)}</p>' if brief.notes else ""
    return f"""
<section class="brief-card">
  <div class="brief-stats">{stats_html}</div>
  {chips_html}
  {notes_html}
</section>"""


def _recommendation(card: DecisionCard) -> str:
    rec = card.recommendation if isinstance(card.recommendation, dict) else {}
    summary = _text(rec.get("summary")).strip()
    names = {hotel.hotel_id: hotel.name for hotel in card.hotels}
    budget = names.get(_text(rec.get("budget_pick")))
    location = names.get(_text(rec.get("location_pick")))
    picks: list[tuple[str, str]] = []
    if budget and location and budget != location:
        picks.append(("预算优先", budget))
        picks.append(("位置优先", location))
    elif budget or location:
        picks.append(("综合首选", budget or location))
    if not summary and not picks:
        return ""
    summary_html = f"<p>{_esc(summary)}</p>" if summary else ""
    picks_html = "".join(
        f'<div class="pick"><span>{label}</span><strong>{_esc(name)}</strong></div>'
        for label, name in picks
    )
    picks_block = f'<div class="picks">{picks_html}</div>' if picks_html else ""
    return f"""
<section class="recommendation">
  <p class="eyebrow">总建议</p>
  {summary_html}
  {picks_block}
</section>"""


def _hotel_card(
    hotel: CardHotel,
    index: int,
    source_titles: dict[str, str],
    base_url: str | None,
) -> str:
    meta_bits: list[str] = []
    if hotel.rating > 0:
        meta_bits.append(f"评分 {hotel.rating:.1f}")
    if hotel.review_count > 0:
        meta_bits.append(f"{hotel.review_count} 条评价")
    if hotel.distance_to_anchor_km is not None:
        anchor = hotel.anchor or "锚点"
        meta_bits.append(f"距{_esc(anchor)} {hotel.distance_to_anchor_km:.1f} km")
    meta_html = f'<p class="meta">{" · ".join(meta_bits)}</p>' if meta_bits else ""

    tags: list[str] = []
    if hotel.breakfast is True:
        tags.append("含早")
    if hotel.cancelable is True:
        tags.append("可取消")
    tags_html = (
        '<div class="tags">'
        + "".join(f'<span class="tag">{tag}</span>' for tag in tags)
        + "</div>"
        if tags
        else ""
    )

    if hotel.price_cny is None:
        price_html = '<div class="price"><span class="price-na">价格暂不可用</span></div>'
    else:
        price_status = _normalize_price_status(hotel.price_status)
        price_html = (
            '<div class="price">'
            f'<div><span class="amount">¥{hotel.price_cny:,.0f}</span>'
            '<span class="unit">/晚</span></div>'
            f'<span class="badge badge-{price_status}">{PRICE_LABELS[price_status]}</span>'
            "</div>"
        )

    reasons = hotel.reasons or ["符合本次简报的基本筛选条件"]
    reasons_html = "".join(f"<li>{_esc(reason)}</li>" for reason in reasons)
    tradeoffs_html = ""
    if hotel.tradeoffs:
        tradeoffs_html = (
            '<ul class="tradeoffs">'
            + "".join(f"<li>{_esc(item)}</li>" for item in hotel.tradeoffs)
            + "</ul>"
        )

    evidence_titles: list[str] = []
    for source_id in hotel.evidence_ids:
        title = source_titles.get(_text(source_id))
        if title and title not in evidence_titles:
            evidence_titles.append(title)
    evidence_html = ""
    if evidence_titles:
        evidence_html = f'<p class="evidence">依据：{_esc("、".join(evidence_titles[:2]))}</p>'

    url = _safe_url(hotel.booking_url, base_url)
    if url:
        booking = (
            f'<a class="book-btn" href="{_esc(url)}" target="_blank" '
            'rel="noopener noreferrer nofollow">查看预订</a>'
        )
    else:
        booking = (
            '<span class="book-btn is-disabled" aria-disabled="true">查看预订</span>'
        )

    return f"""
<article class="hotel">
  <div class="hotel-top">
    <div class="rank" aria-hidden="true">{index + 1:02d}</div>
    <div class="hotel-title">
      <h3>{_esc(hotel.name)}</h3>
      {meta_html}
    </div>
    {price_html}
  </div>
  {tags_html}
  <ul class="reasons">{reasons_html}</ul>
  {tradeoffs_html}
  {evidence_html}
  <div class="perf" aria-hidden="true"></div>
  {booking}
</article>"""


def _hotels_section(card: DecisionCard, base_url: str | None) -> str:
    source_titles = {
        _text(source.get("id")): _text(source.get("title"))
        for source in card.sources
        if isinstance(source, dict)
    }
    cards = "".join(
        _hotel_card(hotel, index, source_titles, base_url)
        for index, hotel in enumerate(card.hotels)
    )
    disabled_note = ""
    booking_urls = [_safe_url(hotel.booking_url, base_url) for hotel in card.hotels]
    if booking_urls and any(url is None for url in booking_urls):
        prefix = (
            "静态示例中预订按钮不可跳转"
            if all(url is None for url in booking_urls)
            else "部分预订按钮不可跳转"
        )
        disabled_note = (
            f'<p class="booking-note">{prefix}；部署后经 '
            "<code>/go/...</code> 记录点击并跳转。</p>"
        )
    return f"""
<section class="section">
  <div class="section-head"><h2>推荐酒店</h2><span>{len(card.hotels)} 个方案</span></div>
  {cards}
  {disabled_note}
</section>"""


def _why_not(card: DecisionCard) -> str:
    items = [item for item in card.why_not if isinstance(item, dict)]
    if not items:
        return ""
    rows = "".join(
        f'<li><strong>{_esc(item.get("name") or "未命名酒店")}</strong>'
        f'<span>{_esc(item.get("reason") or "")}</span></li>'
        for item in items
    )
    return f"""
<section class="section">
  <div class="section-head"><h2>为什么不是这些</h2><span>WHY NOT</span></div>
  <div class="why-not"><ul>{rows}</ul></div>
</section>"""


def _context_section(card: DecisionCard) -> str:
    blocks = card.context if isinstance(card.context, dict) else {}
    items = []
    for key in CONTEXT_ORDER:
        block = blocks.get(key)
        summary = _text(block.get("summary")).strip() if isinstance(block, dict) else ""
        source = _text(block.get("source")).strip() if isinstance(block, dict) else ""
        missing = not summary
        summary_html = _esc(summary) if summary else "暂不可用"
        source_html = ""
        if source and not missing:
            source_html = f'<span class="context-source">{_esc(source)}</span>'
        items.append(
            f'<div class="context-item{" is-missing" if missing else ""}">'
            f'<span class="context-label">{CONTEXT_LABELS[key]}</span>'
            f"<p>{summary_html}</p>{source_html}</div>"
        )
    return f"""
<section class="section">
  <div class="section-head"><h2>周边情况</h2><span>天气 · 交通 · 活动</span></div>
  <div class="context-grid">{"".join(items)}</div>
</section>"""


def _sources_section(card: DecisionCard) -> str:
    rows = []
    for source in card.sources:
        if not isinstance(source, dict):
            continue
        title = _text(source.get("title")).strip() or "未命名来源"
        kind = SOURCE_KIND_LABELS.get(
            _text(source.get("kind")), _text(source.get("kind")) or "来源"
        )
        url = _safe_url(source.get("url"), None)
        if url:
            title_html = (
                f'<a href="{_esc(url)}" target="_blank" '
                f'rel="noopener noreferrer nofollow">{_esc(title)}'
                '<span aria-hidden="true"> ↗</span></a>'
            )
        else:
            title_html = _esc(title)
        fetched = _fmt_time(source.get("fetched_at"))
        rows.append(
            f'<li><span class="source-kind">{_esc(kind)}</span>'
            f'<span class="source-title">{title_html}</span>'
            f'<span class="source-time">{_esc(fetched)}</span></li>'
        )
    if not rows:
        return ""
    return f"""
<section class="section">
  <div class="section-head"><h2>来源</h2><span>SOURCES</span></div>
  <ul class="sources">{"".join(rows)}</ul>
</section>"""


def _gaps_section(steps: Any, status: str) -> str:
    if status == "ready" or not isinstance(steps, list):
        return ""
    failed = [
        step
        for step in steps
        if isinstance(step, dict) and _text(step.get("status")) not in ("", "ok")
    ]
    if not failed:
        return ""
    rows = "".join(
        f'<li><strong>{_esc(_step_label(_text(step.get("step"))))}</strong>'
        f'<span>{_esc(step.get("error") or "未说明原因")}</span></li>'
        for step in failed
    )
    return f"""
<details class="gaps">
  <summary>查看缺失来源（{len(failed)} 项）</summary>
  <ul>{rows}</ul>
</details>"""


def _footer(card: DecisionCard) -> str:
    meta = [
        ("模型", card.model),
        ("成本", f"¥{card.cost_cny:.4f}" if card.cost_cny else "¥0"),
        ("生成", _fmt_time(card.generated_at)),
    ]
    meta_html = "".join(
        f"<span>{_esc(label)} {_esc(value)}</span>" for label, value in meta if value
    )
    return f"""
<footer>
  <p>{_esc(card.disclaimer)}</p>
  <div class="meta-line">{meta_html}</div>
</footer>"""


def _body(
    card: DecisionCard, status: str, steps: Any, base_url: str | None
) -> str:
    parts = [
        _masthead(status),
        _status_note(status),
        _hero(card),
        _brief_section(card),
        _recommendation(card),
        _hotels_section(card, base_url),
        _why_not(card),
        _context_section(card),
        _sources_section(card),
        _gaps_section(steps, status),
        _footer(card),
    ]
    return "\n".join(part for part in parts if part)


_CSS = """
:root {
  --paper: #f2ede2;
  --card: #fffdf7;
  --ink: #1d1a15;
  --muted: #6e6759;
  --line: #ded6c5;
  --pine: #1d4b3e;
  --pine-soft: #e6eee8;
  --clay: #9a4f2c;
  --clay-soft: #f6e8dd;
  --amber: #8a5a12;
  --amber-soft: #f7ecd8;
  --red: #8c2f2f;
  --red-soft: #f7e3e3;
  --serif: "Songti SC", "STSong", "Noto Serif CJK SC", "Source Han Serif SC", "SimSun", serif;
  --sans: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif;
  --mono: "SFMono-Regular", Consolas, "Liberation Mono", monospace;
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0;
  background: var(--paper);
  color: var(--ink);
  font-family: var(--sans);
  font-size: 15px;
  line-height: 1.6;
}
.page { max-width: 860px; margin: 0 auto; padding: 26px 16px 52px; }
a { color: inherit; }
a:focus-visible, summary:focus-visible {
  outline: 2px solid var(--pine);
  outline-offset: 2px;
}
.masthead {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  border-bottom: 3px double var(--ink);
  padding-bottom: 12px;
}
.brand {
  font-family: var(--serif);
  font-size: 19px;
  font-weight: 700;
  letter-spacing: 0.22em;
  line-height: 1.1;
}
.brand span {
  display: block;
  margin-top: 3px;
  font-family: var(--sans);
  font-size: 9px;
  font-weight: 500;
  letter-spacing: 0.2em;
  color: var(--muted);
}
.status {
  flex: none;
  border: 1px solid currentColor;
  padding: 5px 10px;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.08em;
  white-space: nowrap;
}
.status-ready { color: var(--pine); background: var(--pine-soft); }
.status-partial { color: var(--amber); background: var(--amber-soft); }
.status-failed { color: var(--red); background: var(--red-soft); }
.status-note {
  margin: 10px 0 0;
  font-size: 12px;
  line-height: 1.5;
}
.status-note-partial { color: var(--amber); }
.status-note-failed { color: var(--red); }
.hero { padding: 26px 0 16px; }
.kicker {
  margin: 0;
  font-family: var(--mono);
  font-size: 9px;
  letter-spacing: 0.22em;
  color: var(--muted);
  text-transform: uppercase;
}
h1 {
  margin: 8px 0 6px;
  font-family: var(--serif);
  font-size: clamp(30px, 7.4vw, 44px);
  font-weight: 700;
  line-height: 1.12;
  letter-spacing: 0.01em;
}
.hero-sub { margin: 0; color: var(--muted); font-size: 13px; }
.brief-card { margin-top: 4px; }
.brief-stats {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 1px;
  border: 1px solid var(--line);
  background: var(--line);
}
.stat { background: var(--card); padding: 11px 12px; min-width: 0; }
.stat span {
  display: block;
  font-size: 9px;
  letter-spacing: 0.16em;
  color: var(--muted);
}
.stat strong {
  display: block;
  margin-top: 2px;
  font-size: 15px;
  font-weight: 650;
  overflow-wrap: anywhere;
}
.chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.chip {
  border: 1px solid var(--line);
  background: var(--card);
  padding: 2px 9px;
  font-size: 11px;
}
.brief-notes {
  margin: 10px 0 0;
  padding-left: 10px;
  border-left: 2px solid var(--line);
  color: var(--muted);
  font-size: 12px;
  line-height: 1.55;
}
.recommendation {
  margin-top: 18px;
  padding: 18px 18px 16px;
  background: var(--pine);
  color: #f8f3e7;
}
.eyebrow {
  margin: 0 0 6px;
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.2em;
  color: #b9d2c5;
}
.recommendation p {
  margin: 0;
  font-family: var(--serif);
  font-size: 18px;
  line-height: 1.55;
}
.picks {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid rgba(248, 243, 231, 0.28);
}
.pick span {
  display: block;
  font-size: 9px;
  letter-spacing: 0.14em;
  color: #b9d2c5;
}
.pick strong { font-size: 14px; font-weight: 650; }
.section { margin-top: 28px; }
.section-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 10px;
}
.section-head h2 {
  margin: 0;
  font-family: var(--serif);
  font-size: 19px;
  font-weight: 700;
  letter-spacing: 0.02em;
}
.section-head span {
  font-family: var(--mono);
  font-size: 9px;
  letter-spacing: 0.14em;
  color: var(--muted);
}
.hotel {
  background: var(--card);
  border: 1px solid var(--line);
  margin-bottom: 12px;
  box-shadow: 0 1px 0 rgba(29, 26, 21, 0.04);
}
.hotel-top {
  display: grid;
  grid-template-columns: 38px minmax(0, 1fr) auto;
  gap: 10px;
  align-items: start;
  padding: 15px 14px 10px;
}
.rank {
  padding-right: 8px;
  border-right: 1px solid var(--line);
  font-family: var(--serif);
  font-size: 24px;
  font-weight: 700;
  line-height: 1.1;
  color: var(--pine);
}
.hotel-title h3 {
  margin: 0;
  font-family: var(--serif);
  font-size: 19px;
  font-weight: 700;
  line-height: 1.3;
  overflow-wrap: anywhere;
}
.meta { margin: 3px 0 0; color: var(--muted); font-size: 11px; line-height: 1.45; }
.price {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 3px;
  text-align: right;
}
.price .amount {
  font-family: var(--serif);
  font-size: 25px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  line-height: 1;
}
.price .unit { margin-left: 2px; color: var(--muted); font-size: 10px; }
.price-na { color: var(--muted); font-size: 12px; line-height: 1.4; }
.badge {
  display: inline-block;
  border: 1px solid currentColor;
  padding: 1px 5px;
  font-size: 9px;
  font-weight: 650;
  letter-spacing: 0.04em;
  white-space: nowrap;
}
.badge-live { color: var(--pine); background: var(--pine-soft); }
.badge-cached { color: var(--amber); background: var(--amber-soft); }
.badge-stale { color: var(--clay); background: var(--clay-soft); }
.badge-unavailable { color: var(--muted); background: #f1ede4; }
.tags {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  padding: 0 14px 10px 62px;
}
.tag {
  border: 1px solid var(--line);
  background: var(--pine-soft);
  padding: 1px 7px;
  color: var(--pine);
  font-size: 10px;
  font-weight: 600;
}
.reasons, .tradeoffs { margin: 0 14px; padding: 0; list-style: none; font-size: 13px; }
.reasons li { position: relative; margin: 4px 0; padding-left: 17px; line-height: 1.5; }
.reasons li::before {
  content: "✓";
  position: absolute;
  left: 0;
  color: var(--pine);
  font-weight: 700;
}
.tradeoffs {
  margin-top: 8px;
  padding-top: 7px;
  border-top: 1px dashed var(--line);
  color: var(--clay);
}
.tradeoffs li { position: relative; margin: 4px 0; padding-left: 18px; line-height: 1.5; }
.tradeoffs li::before {
  content: "!";
  position: absolute;
  left: 1px;
  top: 2px;
  width: 12px;
  height: 12px;
  border: 1px solid currentColor;
  border-radius: 50%;
  font-size: 9px;
  font-weight: 700;
  line-height: 11px;
  text-align: center;
}
.evidence { margin: 8px 14px 0; color: var(--muted); font-size: 10px; line-height: 1.5; }
.perf { position: relative; margin-top: 12px; border-top: 1px dashed var(--line); }
.perf::before, .perf::after {
  content: "";
  position: absolute;
  top: -6px;
  width: 11px;
  height: 11px;
  border: 1px solid var(--line);
  border-radius: 50%;
  background: var(--paper);
}
.perf::before { left: -6px; }
.perf::after { right: -6px; }
.book-btn {
  display: block;
  margin: 10px 14px 14px;
  padding: 9px 10px;
  background: var(--pine);
  color: #fffdf7;
  font-size: 12px;
  font-weight: 650;
  letter-spacing: 0.06em;
  text-align: center;
  text-decoration: none;
}
.book-btn:hover { background: #163c31; }
.book-btn.is-disabled {
  border: 1px dashed var(--line);
  background: transparent;
  color: var(--muted);
  font-weight: 500;
}
.booking-note { margin: 2px 0 0; color: var(--muted); font-size: 10px; line-height: 1.5; }
.booking-note code { font-family: var(--mono); font-size: 9px; }
.why-not {
  border: 1px solid var(--line);
  background: var(--card);
  padding: 12px 14px;
}
.why-not ul { margin: 0; padding: 0; list-style: none; font-size: 13px; }
.why-not li { padding: 5px 0; border-top: 1px dashed var(--line); }
.why-not li:first-child { border-top: 0; padding-top: 0; }
.why-not li:last-child { padding-bottom: 0; }
.why-not strong { font-weight: 650; }
.why-not span { display: block; margin-top: 1px; color: var(--muted); font-size: 11px; line-height: 1.5; }
.context-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 1px;
  border: 1px solid var(--line);
  background: var(--line);
}
.context-item { background: var(--card); padding: 12px; min-width: 0; }
.context-label {
  font-size: 9px;
  font-weight: 700;
  letter-spacing: 0.16em;
  color: var(--muted);
}
.context-item p { margin: 5px 0 0; font-size: 12px; line-height: 1.5; overflow-wrap: anywhere; }
.context-item.is-missing p { color: var(--muted); }
.context-source { display: block; margin-top: 5px; color: var(--muted); font-size: 9px; }
.sources { margin: 0; padding: 0; list-style: none; border-top: 1px solid var(--line); }
.sources li {
  display: grid;
  grid-template-columns: 58px minmax(0, 1fr) auto;
  gap: 8px;
  align-items: baseline;
  padding: 7px 0;
  border-bottom: 1px solid var(--line);
  font-size: 11px;
}
.source-kind {
  font-family: var(--mono);
  font-size: 8px;
  letter-spacing: 0.04em;
  color: var(--muted);
}
.source-title { min-width: 0; overflow-wrap: anywhere; line-height: 1.45; }
.source-title a { text-decoration: underline; text-decoration-color: var(--line); text-underline-offset: 2px; }
.source-time { color: var(--muted); font-family: var(--mono); font-size: 8px; white-space: nowrap; }
.gaps {
  margin-top: 16px;
  border: 1px solid var(--line);
  background: var(--card);
  font-size: 11px;
}
.gaps summary { padding: 9px 12px; color: var(--amber); font-weight: 650; cursor: pointer; }
.gaps ul { margin: 0; padding: 0 12px 8px; list-style: none; }
.gaps li {
  display: grid;
  grid-template-columns: 84px minmax(0, 1fr);
  gap: 8px;
  padding: 4px 0;
  border-top: 1px dashed var(--line);
  color: var(--muted);
  line-height: 1.5;
}
.gaps strong { color: var(--ink); font-weight: 600; }
footer {
  margin-top: 30px;
  border-top: 3px double var(--ink);
  padding-top: 10px;
  color: var(--muted);
  font-size: 10px;
  line-height: 1.6;
}
footer p { margin: 0 0 6px; }
.meta-line { display: flex; flex-wrap: wrap; gap: 4px 14px; font-family: var(--mono); font-size: 9px; }
@media (min-width: 720px) {
  .page { padding: 40px 28px 72px; }
  .hotel-top { grid-template-columns: 48px minmax(0, 1fr) auto; padding: 19px 18px 12px; }
  .tags { padding-left: 76px; padding-right: 18px; }
  .reasons, .tradeoffs { margin-left: 18px; margin-right: 18px; }
  .evidence { margin-left: 18px; margin-right: 18px; }
  .book-btn { margin-left: 18px; margin-right: 18px; }
}
@media (prefers-reduced-motion: reduce) {
  * { transition: none !important; animation: none !important; }
}
@media print {
  body { background: #fff; }
  .page { max-width: none; }
}
"""


def render_card_html(
    payload: dict[str, Any] | DecisionCard,
    *,
    base_url: str | None = None,
    status: str | None = None,
    title: str | None = None,
) -> str:
    """Render a research result or bare DecisionCard as one self-contained HTML page."""
    steps: Any = None
    if isinstance(payload, DecisionCard):
        card = payload
        research_status = _normalize_status(status)
    elif isinstance(payload, dict):
        raw_card = payload.get("card") if isinstance(payload.get("card"), dict) else payload
        card = DecisionCard.model_validate(raw_card)
        research_status = _normalize_status(status or payload.get("status"))
        steps = payload.get("steps")
    else:
        raise ValueError("card payload must be a JSON object")

    page_title = title or f"Stay 决策卡 · {card.brief.city}"
    body = _body(card, research_status, steps, base_url)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<title>{_esc(page_title)}</title>
<style>{_CSS}</style>
</head>
<body>
<main class="page">
{body}
</main>
</body>
</html>
"""
