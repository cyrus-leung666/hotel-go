import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import DecisionCard from "@/components/DecisionCard";
import SiteNav from "@/components/SiteNav";
import { ApiError, getShare } from "@/lib/api";
import type { ShareResponse } from "@/lib/types";

export const dynamic = "force-dynamic";

export const metadata: Metadata = {
  title: "Hotel Go · 酒店决策卡",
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
      <main className="hg-page">
        <SiteNav variant="page" />
        <div className="hg-share-body">
          <section className="hg-failure" role="alert">
            <h2>暂时无法加载这张卡</h2>
            <p className="hg-failure-message">
              研究服务可能未启动，或分享链接已失效。
            </p>
            <div className="hg-failure-actions">
              <Link className="hg-cta" href="/">
                返回首页
              </Link>
            </div>
          </section>
        </div>
      </main>
    );
  }

  return (
    <main className="hg-page">
      <SiteNav variant="page" />
      <div className="hg-share-body">
        <p className="hg-share-label">只读分享</p>
        <DecisionCard card={data.card} status={data.status} />
        <div className="hg-share-cta">
          <Link className="hg-cta" href="/">
            我也要查 →
          </Link>
        </div>
      </div>
    </main>
  );
}
