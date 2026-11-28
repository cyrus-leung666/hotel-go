import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import DecisionCard from "@/components/DecisionCard";
import { ApiError, getShare } from "@/lib/api";
import type { ShareResponse } from "@/lib/types";

export const dynamic = "force-dynamic";

export const metadata: Metadata = {
  title: "Stay · 酒店决策卡",
  description: "真实行程简报生成的酒店决策卡。",
};

export default async function SharePage({
  params,
}: {
  params: Promise<{ shareId: string }>;
}) {
  const { shareId } = await params;
  let data: ShareResponse;
  try {
    data = await getShare(shareId);
  } catch (exc) {
    if (exc instanceof ApiError && exc.status === 404) notFound();
    return (
      <main className="shell share-page">
        <header className="share-head">
          <Link className="back-link" href="/">
            ← 新建行程
          </Link>
          <span className="share-label">只读分享</span>
        </header>
        <section className="failure-panel" role="alert">
          <p className="eyebrow">SHARE UNAVAILABLE</p>
          <h2 className="display">暂时无法加载这张卡</h2>
          <p className="failure-message">
            研究服务可能未启动，或分享链接已失效。
          </p>
          <Link className="button-primary" href="/">
            返回首页
          </Link>
        </section>
      </main>
    );
  }

  return (
    <main className="shell share-page">
      <header className="share-head">
        <Link className="back-link" href="/">
          ← 新建行程
        </Link>
        <span className="share-label">只读分享</span>
      </header>

      <DecisionCard card={data.card} status={data.status} />

      <div className="share-cta">
        <Link className="button-primary" href="/">
          我也要查 →
        </Link>
      </div>
    </main>
  );
}
