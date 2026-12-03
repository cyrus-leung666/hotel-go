import type {
  CardContextBlock,
  CardHotel,
  DecisionCard as DecisionCardData,
  JobStatus,
  PriceStatus,
} from "@/lib/types";
import styles from "./DecisionCard.module.css";

const STATUS_LABELS: Record<JobStatus, string> = {
  queued: "排队中",
  researching: "研究中",
  ready: "信息完整",
  partial: "部分来源缺失",
  failed: "无法生成",
};

const PRICE_LABELS: Record<PriceStatus, string> = {
  live: "实时价",
  cached: "缓存价",
  stale: "可能过期",
  unavailable: "价格暂不可用",
};

const PRICE_CLASS: Record<PriceStatus, string> = {
  live: styles.priceLive,
  cached: styles.priceCached,
  stale: styles.priceStale,
  unavailable: styles.priceUnavailable,
};

const CONTEXT_LABELS: Record<string, string> = {
  weather: "天气",
  traffic: "交通",
  events: "活动",
};

const CONTEXT_ORDER = ["weather", "traffic", "events"] as const;

const SOURCE_KINDS: Record<string, string> = {
  hotel: "酒店价格",
  web: "攻略",
  weather: "天气",
  traffic: "交通",
  events: "活动",
};

function formatDate(value: string): string {
  return value.replaceAll("-", ".");
}

function formatTime(value?: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function formatShortTime(value?: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date
    .toLocaleString("zh-CN", {
      timeZone: "Asia/Shanghai",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    })
    .replaceAll("/", "-");
}

function safeHref(value?: string | null): string | null {
  if (!value) return null;
  return /^https?:\/\//i.test(value) ? value : null;
}

function hotelMeta(hotel: CardHotel): string {
  const bits: string[] = [];
  if (hotel.rating > 0) bits.push(`评分 ${hotel.rating.toFixed(1)}`);
  if (hotel.review_count > 0) bits.push(`${hotel.review_count} 条评价`);
  if (hotel.distance_to_anchor_km != null) {
    bits.push(`距${hotel.anchor || "锚点"} ${hotel.distance_to_anchor_km.toFixed(1)} km`);
  }
  return bits.join(" · ");
}

function evidenceTitles(hotel: CardHotel, card: DecisionCardData): string[] {
  const byId = new Map(card.sources.map((source) => [source.id, source.title]));
  const titles: string[] = [];
  for (const id of hotel.evidence_ids) {
    const title = byId.get(id);
    if (title && !titles.includes(title)) titles.push(title);
  }
  return titles.slice(0, 2);
}

function contextBlock(
  card: DecisionCardData,
  key: string,
): { summary?: string; source?: string; missing: boolean } {
  const block: CardContextBlock | undefined = card.context?.[key];
  const summary = block?.summary?.trim();
  return {
    summary,
    source: block?.source,
    missing: !summary,
  };
}

function recommendationPicks(card: DecisionCardData) {
  const names = new Map(card.hotels.map((hotel) => [hotel.hotel_id, hotel.name]));
  const budget = card.recommendation?.budget_pick
    ? names.get(card.recommendation.budget_pick)
    : undefined;
  const location = card.recommendation?.location_pick
    ? names.get(card.recommendation.location_pick)
    : undefined;
  if (budget && location && budget !== location) {
    return [
      { label: "预算优先", name: budget },
      { label: "位置优先", name: location },
    ];
  }
  const single = budget || location;
  return single ? [{ label: "综合首选", name: single }] : [];
}

export default function DecisionCard({
  card,
  status = "ready",
  titleAs = "h1",
}: {
  card: DecisionCardData;
  status?: JobStatus;
  titleAs?: "h1" | "h2";
}) {
  const TitleTag = titleAs;
  const brief = card.brief;
  const nights = Math.max(
    0,
    Math.round(
      (new Date(brief.checkout).getTime() - new Date(brief.checkin).getTime()) /
        86400000,
    ),
  );
  const picks = recommendationPicks(card);
  const disabledBooking = card.hotels.some((hotel) => !safeHref(hotel.booking_url));
  const statusClass =
    status === "partial"
      ? styles.statusPartial
      : status === "failed"
        ? styles.statusFailed
        : styles.statusReady;

  return (
    <article className={styles.card}>
      <header className={styles.masthead}>
        <div className={styles.brand}>
          HOTEL GO<span>行前酒店决策</span>
        </div>
        <span className={`${styles.status} ${statusClass}`}>
          {STATUS_LABELS[status]}
        </span>
      </header>

      {status === "partial" ? (
        <p className={styles.statusNote}>
          部分可选来源缺失，卡片仍可用；缺口见下方说明。
        </p>
      ) : null}

      <section className={styles.hero}>
        <TitleTag className={styles.title}>{brief.city} · 酒店决策卡</TitleTag>
        <p className={styles.heroSub}>
          {formatDate(brief.checkin)} — {formatDate(brief.checkout)} · {nights} 晚 ·{" "}
          {brief.party}
        </p>
      </section>

      <section className={styles.brief}>
        <div className={styles.briefStats}>
          <div className={styles.stat}>
            <span>预算</span>
            <strong>¥{brief.budget_per_night.toLocaleString("zh-CN")}/晚</strong>
          </div>
          <div className={styles.stat}>
            <span>同行</span>
            <strong>{brief.party}</strong>
          </div>
          <div className={styles.stat}>
            <span>{brief.origin ? "出发" : "晚数"}</span>
            <strong>{brief.origin || `${nights} 晚`}</strong>
          </div>
        </div>
        {brief.preferences.length ? (
          <div className={styles.chips}>
            {brief.preferences.map((preference) => (
              <span key={preference} className={styles.chip}>
                {preference}
              </span>
            ))}
          </div>
        ) : null}
        {brief.notes ? <p className={styles.notes}>{brief.notes}</p> : null}
      </section>

      {card.recommendation?.summary || picks.length ? (
        <section className={styles.recommendation}>
          <p className={styles.recLabel}>总建议</p>
          {card.recommendation?.summary ? (
            <p>{card.recommendation.summary}</p>
          ) : null}
          {picks.length ? (
            <div className={styles.picks}>
              {picks.map((pick) => (
                <div key={pick.label} className={styles.pick}>
                  <span>{pick.label}</span>
                  <strong>{pick.name}</strong>
                </div>
              ))}
            </div>
          ) : null}
        </section>
      ) : null}

      <section className={styles.section}>
        <div className={styles.sectionHead}>
          <h2>推荐酒店</h2>
          <span>{card.hotels.length} 个方案</span>
        </div>
        {card.hotels.map((hotel, index) => {
          const meta = hotelMeta(hotel);
          const evidence = evidenceTitles(hotel, card);
          const href = safeHref(hotel.booking_url);
          const priceStatus = PRICE_LABELS[hotel.price_status]
            ? hotel.price_status
            : "unavailable";
          return (
            <article key={hotel.hotel_id} className={styles.hotel}>
              <div className={styles.hotelTop}>
                <div className={styles.rank} aria-hidden="true">
                  {String(index + 1).padStart(2, "0")}
                </div>
                <div className={styles.hotelTitle}>
                  <h3>{hotel.name}</h3>
                  {meta ? <p className={styles.meta}>{meta}</p> : null}
                </div>
                <div className={styles.price}>
                  {hotel.price_cny == null ? (
                    <span className={styles.priceNa}>价格暂不可用</span>
                  ) : (
                    <>
                      <div>
                        <span className={styles.amount}>
                          ¥{hotel.price_cny.toLocaleString("zh-CN")}
                        </span>
                        <span className={styles.unit}>/晚</span>
                      </div>
                      <span
                        className={`${styles.priceBadge} ${PRICE_CLASS[priceStatus]}`}
                      >
                        {PRICE_LABELS[priceStatus]}
                      </span>
                    </>
                  )}
                </div>
              </div>

              {hotel.breakfast || hotel.cancelable ? (
                <div className={styles.tags}>
                  {hotel.breakfast ? <span>含早</span> : null}
                  {hotel.cancelable ? <span>可取消</span> : null}
                </div>
              ) : null}

              <ul className={styles.reasons}>
                {(hotel.reasons.length
                  ? hotel.reasons
                  : ["符合本次简报的基本筛选条件"]
                ).map((reason) => (
                  <li key={reason}>{reason}</li>
                ))}
              </ul>

              {hotel.tradeoffs.length ? (
                <ul className={styles.tradeoffs}>
                  {hotel.tradeoffs.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              ) : null}

              {evidence.length ? (
                <p className={styles.evidence}>依据：{evidence.join("、")}</p>
              ) : null}

              <div className={styles.perf} aria-hidden="true" />

              {href ? (
                <a
                  className={styles.bookBtn}
                  href={href}
                  target="_blank"
                  rel="noopener noreferrer nofollow"
                >
                  查看预订
                </a>
              ) : (
                <span
                  className={`${styles.bookBtn} ${styles.disabled}`}
                  aria-disabled="true"
                >
                  查看预订
                </span>
              )}
            </article>
          );
        })}
        {disabledBooking ? (
          <p className={styles.bookingNote}>
            静态示例中预订按钮不可跳转；部署后经 <code>/go/...</code> 记录点击并跳转。
          </p>
        ) : null}
      </section>

      {card.why_not.length ? (
        <section className={styles.section}>
          <div className={styles.sectionHead}>
            <h2>为什么不是这些</h2>
          </div>
          <div className={styles.whyNot}>
            <ul>
              {card.why_not.map((item) => (
                <li key={`${item.name}-${item.reason}`}>
                  <strong>{item.name}</strong>
                  <span>{item.reason}</span>
                </li>
              ))}
            </ul>
          </div>
        </section>
      ) : null}

      <section className={styles.section}>
        <div className={styles.sectionHead}>
          <h2>周边情况</h2>
        </div>
        <div className={styles.contextGrid}>
          {CONTEXT_ORDER.map((key) => {
            const block = contextBlock(card, key);
            return (
              <div
                key={key}
                className={`${styles.contextItem} ${block.missing ? styles.missing : ""}`}
              >
                <span className={styles.contextLabel}>{CONTEXT_LABELS[key]}</span>
                <p>{block.summary || "暂不可用"}</p>
                {block.source && !block.missing ? (
                  <span className={styles.contextSource}>{block.source}</span>
                ) : null}
              </div>
            );
          })}
        </div>
      </section>

      {card.sources.length ? (
        <section className={styles.section}>
          <div className={styles.sectionHead}>
            <h2>来源</h2>
          </div>
          <ul className={styles.sources}>
            {card.sources.map((source) => {
              const href = safeHref(source.url);
              return (
                <li key={`${source.id}-${source.title}`}>
                  <span className={styles.sourceKind}>
                    {SOURCE_KINDS[source.kind] ?? source.kind ?? "来源"}
                  </span>
                  <span className={styles.sourceTitle}>
                    {href ? (
                      <a
                        href={href}
                        target="_blank"
                        rel="noopener noreferrer nofollow"
                      >
                        {source.title}
                      </a>
                    ) : (
                      source.title
                    )}
                  </span>
                  <span className={styles.sourceTime}>
                    {formatShortTime(source.fetched_at)}
                  </span>
                </li>
              );
            })}
          </ul>
        </section>
      ) : null}

      <footer className={styles.footer}>
        <p>{card.disclaimer}</p>
        <div className={styles.metaLine}>
          <span>模型 {card.model}</span>
          <span>成本 ¥{card.cost_cny.toFixed(4)}</span>
          <span>生成 {formatTime(card.generated_at)}</span>
        </div>
      </footer>
    </article>
  );
}
