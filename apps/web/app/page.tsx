import Link from "next/link";

import ExampleShareLink from "@/components/ExampleShareLink";
import HomeExperience from "@/components/HomeExperience";
import SiteNav from "@/components/SiteNav";

export default function HomePage() {
  return (
    <>
      <SiteNav />
      <main className="hg-home">
        <HomeExperience />

        <section className="hg-below" id="how">
          <h2>
            翻完 30 家酒店，
            <br />
            只留 3 个能执行的选择。
          </h2>
          <p className="hg-below-lede">
            先比价，再查天气、通勤和周边，最后读攻略与评价。
            每一步都留下来源和时间，你可以核对，也可以重跑。
          </p>

          <div className="hg-steps">
            <div className="hg-step">
              <h3>先看真实价格</h3>
              <p>只采用带来源与抓取时间的价格；缓存价、可能过期和不可用都会明确标注。</p>
            </div>
            <div className="hg-step">
              <h3>再算住在这里的代价</h3>
              <p>天气、地铁与打车时间、当天活动一起进入判断，而不是只看酒店评分。</p>
            </div>
            <div className="hg-step">
              <h3>最后写清为什么</h3>
              <p>每家酒店都有推荐理由与代价；被过滤的高分低价选项也会解释原因。</p>
            </div>
          </div>
        </section>

        <section className="hg-example" id="example">
          <div className="hg-example-copy">
            <h2>
              一张卡，
              <br />
              先把取舍写清楚。
            </h2>
            <p>
              价格、评分、通勤和推荐理由按固定顺序排布。
              不用在十几个标签页之间来回对照。
            </p>
            <ul className="hg-check-list">
              <li>总建议先给结论：预算优先选谁，位置优先选谁。</li>
              <li>3 家候选固定扫读顺序，价格与状态右对齐。</li>
              <li>“为什么不是这些”解释被过滤的选项。</li>
              <li>来源、抓取时间、模型与成本都可以展开核对。</li>
            </ul>
            <ExampleShareLink />
          </div>

          <div className="hg-example-card" aria-label="示例决策卡">
            <div className="hg-example-top">
              <div>
                <h3>静安寺，2 晚，¥800/晚</h3>
                <p className="hg-example-meta">上海 · 酒店决策卡</p>
              </div>
              <span className="hg-badge">信息完整</span>
            </div>

            <div className="hg-advice">
              <span>总建议</span>
              <p>住静安寺。预算优先选 A，想离外滩更近选 B；带父母不建议选 C。</p>
            </div>

            <div className="hg-hotel-row">
              <span className="hg-hotel-rank">01</span>
              <div className="hg-hotel-main">
                <strong>静安昆仑大酒店</strong>
                <span>静安寺 · 4.7 分 · 距地铁 280m</span>
              </div>
              <span className="hg-hotel-price">¥688</span>
            </div>
            <div className="hg-hotel-row">
              <span className="hg-hotel-rank">02</span>
              <div className="hg-hotel-main">
                <strong>外滩某设计酒店</strong>
                <span>外滩 · 4.6 分 · 距地铁 520m</span>
              </div>
              <span className="hg-hotel-price">¥792</span>
            </div>
            <div className="hg-hotel-row">
              <span className="hg-hotel-rank">03</span>
              <div className="hg-hotel-main">
                <strong>南京西路某连锁</strong>
                <span>南京西路 · 4.5 分 · 距地铁 160m</span>
              </div>
              <span className="hg-hotel-price">¥566</span>
            </div>

            <div className="hg-example-note">
              为什么不是外滩某江景酒店：周末溢价 42%，且多条评价提到临街噪音；
              带父母时，静安寺的安静与地铁距离更稳。
            </div>
            <div className="hg-example-foot">
              <span>价格来源：SerpApi · 12-03 14:20</span>
              <span>示例数据</span>
            </div>
          </div>
        </section>
      </main>

      <footer className="hg-footer">
        <span>Hotel Go · 行前酒店决策</span>
        <span>价格与库存以预订页为准；当前版本不提供代订或支付。</span>
        <Link href="/sources">图片版权 / 数据来源</Link>
      </footer>
    </>
  );
}
