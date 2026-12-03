import type { Metadata } from "next";
import Link from "next/link";

import SiteNav from "@/components/SiteNav";

export const metadata: Metadata = {
  title: "Hotel Go · 数据来源",
  description: "Hotel Go 的价格、交通、天气、活动、网页搜索、模型与图片版权来源。",
};

const DATA_SOURCES = [
  {
    name: "酒店价格 / 房型",
    detail: "SerpApi Google Hotels",
    href: "https://serpapi.com/",
  },
  {
    name: "交通与距离",
    detail: "高德地图开放平台",
    href: "https://lbs.amap.com/",
  },
  {
    name: "天气",
    detail: "Open-Meteo",
    href: "https://open-meteo.com/",
  },
  {
    name: "活动",
    detail: "Google Events",
    href: null,
  },
  {
    name: "网页搜索 / 正文",
    detail: "博查",
    href: "https://bochaai.com/",
  },
  {
    name: "综合与写作",
    detail: "DeepSeek",
    href: "https://www.deepseek.com/",
  },
];

const IMAGE_CREDITS = [
  {
    label: "上海 · 陆家嘴夜景",
    author: "Larry Qian",
    license: "CC0",
    href: "https://commons.wikimedia.org/wiki/File:Shanghai_Lujiazui_night_skyline_2017_-_Flickr.jpg",
  },
  {
    label: "上海 · 外滩暮色",
    author: "Lloyd Tudor",
    license: "CC BY-SA 4.0",
    href: "https://commons.wikimedia.org/wiki/File:Pudong_skyline_at_dusk.jpg",
  },
  {
    label: "上海 · 武康路",
    author: "Livelikerw",
    license: "CC BY-SA 3.0",
    href: "https://commons.wikimedia.org/wiki/File:Street_View_of_Wukang_Road.JPG",
  },
  {
    label: "广州 · 广州塔",
    author: "Tim Wu",
    license: "CC BY-SA 4.0",
    href: "https://commons.wikimedia.org/wiki/File:Canton_Tower_at_Night_20230722.jpg",
  },
  {
    label: "广州 · 珠江新城",
    author: "Dairui Chen tallnut",
    license: "CC0",
    href: "https://commons.wikimedia.org/wiki/File:Guangzhou_at_night_-_2017.jpg",
  },
  {
    label: "广州 · 珠江全景",
    author: "Josephua",
    license: "CC BY-SA 4.0",
    href: "https://commons.wikimedia.org/wiki/File:GuangzhouSkyline2020.jpg",
  },
  {
    label: "深圳 · 福田天际线",
    author: "Sparktour",
    license: "CC BY-SA 4.0",
    href: "https://commons.wikimedia.org/wiki/File:Skyline_of_Futian_District_in_2018.5.jpg",
  },
  {
    label: "深圳 · 深圳湾夜景",
    author: "Sparktour",
    license: "CC BY-SA 4.0",
    href: "https://commons.wikimedia.org/wiki/File:Night_View_of_Office_Buildings_in_Shenzhen_Bay.jpg",
  },
  {
    label: "深圳 · 深圳湾大桥",
    author: "Sparktour",
    license: "CC BY-SA 4.0",
    href: "https://commons.wikimedia.org/wiki/File:Sunset_in_Senzhen_Bay_(Deep_Bay)_Bridge.jpg",
  },
];

export default function SourcesPage() {
  return (
    <main className="hg-page">
      <SiteNav variant="page" />
      <div className="hg-sources">
        <h1>数据来源</h1>
        <p className="hg-sources-lede">
          Hotel Go 只把可核对的数据写进决策卡：价格、交通、天气、活动、网页攻略
          都保留来源与抓取时间；缺失的步骤会明确标注，而不是补一个看起来合理的数字。
        </p>

        <section className="hg-source-group">
          <h2>研究数据</h2>
          <ul className="hg-source-list">
            {DATA_SOURCES.map((source) => (
              <li key={source.name} className="hg-source-item">
                <strong>{source.name}</strong>
                <span>
                  {source.href ? (
                    <a
                      href={source.href}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      {source.detail}
                    </a>
                  ) : (
                    source.detail
                  )}
                </span>
              </li>
            ))}
          </ul>
        </section>

        <section className="hg-source-group">
          <h2>城市图片</h2>
          <ul className="hg-source-list">
            {IMAGE_CREDITS.map((image) => (
              <li key={image.label} className="hg-source-item">
                <strong>{image.label}</strong>
                <span>
                  {image.author} · {image.license} ·{" "}
                  <a
                    href={image.href}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    Wikimedia Commons
                  </a>
                </span>
              </li>
            ))}
          </ul>
          <p className="hg-sources-note">
            图片仅用于演示视觉方向；其中 CC BY-SA 素材的裁切与调色版本按相同许可分享。
            生产上线前建议替换为更宽松授权或自有素材。
          </p>
        </section>

        <section className="hg-source-group">
          <h2>字体</h2>
          <ul className="hg-source-list">
            <li className="hg-source-item">
              <strong>Bodoni Moda</strong>
              <span>
                SIL Open Font License 1.1 ·{" "}
                <a href="/fonts/OFL.txt" target="_blank" rel="noreferrer">
                  许可全文
                </a>
              </span>
            </li>
          </ul>
        </section>

        <section className="hg-source-group">
          <h2>免责声明</h2>
          <p className="hg-sources-lede">
            价格与库存以预订页为准；Hotel Go 当前版本不提供代订或支付。
            决策卡中的价格、评分与周边信息会标注抓取时间，过期后请重新研究。
          </p>
          <p className="hg-example-link">
            <Link href="/">← 回到 Hotel Go 首页</Link>
          </p>
        </section>
      </div>
    </main>
  );
}
