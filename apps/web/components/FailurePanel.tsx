import Link from "next/link";

export default function FailurePanel({
  error,
  nextAction,
}: {
  error: string;
  nextAction?: string | null;
}) {
  return (
    <section className="hg-failure" role="alert">
      <h2>这次没有生成决策卡</h2>
      <p className="hg-failure-message">{error}</p>
      {nextAction ? <p className="hg-failure-next">{nextAction}</p> : null}
      <div className="hg-failure-actions">
        <Link className="hg-cta" href="/">
          调整条件后重试
        </Link>
        <Link className="hg-btn-ghost" href="/">
          返回首页
        </Link>
      </div>
    </section>
  );
}
