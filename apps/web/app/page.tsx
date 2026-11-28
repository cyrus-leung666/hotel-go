import TripBriefForm from "@/components/TripBriefForm";

const VALUE_POINTS = [
  "3 家候选，逐家写清推荐理由与代价",
  "价格只来自实时 provider，标注来源与时间",
  "天气、通勤、活动一起纳入住宿决策",
  "同一份简报可回放，结果可核对",
];

export default function HomePage() {
  return (
    <main className="shell landing">
      <header className="masthead">
        <div className="brand">
          STAY<span>行前酒店决策</span>
        </div>
        <p className="masthead-note">上海 · 广州 · 深圳</p>
      </header>

      <div className="landing-grid">
        <section className="landing-copy">
          <p className="eyebrow">TRIP DECISION, NOT ANOTHER SEARCH BOX</p>
          <h1 className="display landing-title">
            把一座城市，
            <br />
            整理成一张能执行的
            <br />
            酒店决策卡。
          </h1>
          <p className="lede">
            告诉它城市、日期、预算和同行人。它去比价、查天气、算通勤、读攻略，
            最后只留下 3 家值得住的酒店，以及为什么。
          </p>
          <ul className="value-list">
            {VALUE_POINTS.map((point) => (
              <li key={point}>{point}</li>
            ))}
          </ul>
        </section>

        <TripBriefForm />
      </div>

      <footer className="site-footer">
        <span>Stay · 行前酒店决策</span>
        <span>价格与库存以预订页为准；当前版本不提供代订或支付。</span>
      </footer>
    </main>
  );
}
