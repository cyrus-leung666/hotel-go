import Link from "next/link";

export default function FailurePanel({
  error,
  nextAction,
}: {
  error: string;
  nextAction?: string | null;
}) {
  return (
    <section className="failure-panel" role="alert">
      <p className="eyebrow">RESEARCH FAILED</p>
      <h2 className="display">这次没有生成决策卡</h2>
      <p className="failure-message">{error}</p>
      {nextAction ? <p className="failure-next">{nextAction}</p> : null}
      <div className="failure-actions">
        <Link className="button-primary" href="/">
          调整条件后重试
        </Link>
        <Link className="button-ghost" href="/">
          返回首页
        </Link>
      </div>
    </section>
  );
}
