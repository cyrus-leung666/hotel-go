"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { findCity } from "@/lib/cities";
import { ApiError, getJob, streamUrl } from "@/lib/api";
import type { JobResponse, JobStatus, SSEEvent } from "@/lib/types";
import DecisionCard from "./DecisionCard";
import FailurePanel from "./FailurePanel";
import SiteNav from "./SiteNav";
import StepProgress from "./StepProgress";

const TERMINAL: JobStatus[] = ["ready", "partial", "failed"];

const EVENT_TYPES = [
  "research_started",
  "step_started",
  "step_finished",
  "card_ready",
  "research_failed",
] as const;

function describeError(exc: unknown): { message: string; next?: string | null } {
  if (exc instanceof ApiError) {
    return { message: exc.message, next: exc.nextAction };
  }
  return {
    message: "无法连接研究服务，请确认 API 已启动。",
    next: "运行 make web-api 后重试",
  };
}

export default function ResearchView({ jobId }: { jobId: string }) {
  const [job, setJob] = useState<JobResponse | null>(null);
  const [events, setEvents] = useState<SSEEvent[]>([]);
  const [error, setError] = useState<{ message: string; next?: string | null } | null>(
    null,
  );
  const [loading, setLoading] = useState(true);
  const [polling, setPolling] = useState(false);
  const finishedRef = useRef(false);
  const sourceRef = useRef<EventSource | null>(null);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const stopLive = useCallback(() => {
    sourceRef.current?.close();
    sourceRef.current = null;
    if (timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    finishedRef.current = false;
    setJob(null);
    setEvents([]);
    setError(null);
    setLoading(true);
    setPolling(false);

    function startPolling() {
      if (timerRef.current) return;
      timerRef.current = setInterval(() => {
        void getJob(jobId)
          .then((next) => {
            if (cancelled) return;
            setJob(next);
            setError(null);
            if (TERMINAL.includes(next.status)) {
              finishedRef.current = true;
              stopLive();
              setPolling(false);
              setLoading(false);
            }
          })
          .catch((exc) => {
            if (!cancelled) setError(describeError(exc));
          });
      }, 2000);
    }

    function openStream() {
      const source = new EventSource(streamUrl(jobId));
      sourceRef.current = source;

      const handler = (raw: Event) => {
        const message = raw as MessageEvent<string>;
        let data: SSEEvent;
        try {
          data = JSON.parse(message.data) as SSEEvent;
        } catch {
          return;
        }
        setEvents((prev) => [...prev, data]);
        if (data.type === "card_ready" || data.type === "research_failed") {
          finishedRef.current = true;
          stopLive();
          void getJob(jobId)
            .then((next) => {
              if (cancelled) return;
              setJob(next);
              setError(null);
              setLoading(false);
            })
            .catch((exc) => {
              if (!cancelled) setError(describeError(exc));
            });
        }
      };

      for (const type of EVENT_TYPES) source.addEventListener(type, handler);
      source.onerror = () => {
        if (finishedRef.current) return;
        stopLive();
        setPolling(true);
        startPolling();
      };
    }

    void getJob(jobId)
      .then((initial) => {
        if (cancelled) return;
        setJob(initial);
        setLoading(false);
        if (TERMINAL.includes(initial.status)) {
          finishedRef.current = true;
          return;
        }
        openStream();
      })
      .catch((exc) => {
        if (cancelled) return;
        setError(describeError(exc));
        setLoading(false);
      });

    return () => {
      cancelled = true;
      stopLive();
    };
  }, [jobId, stopLive]);

  const started = events.find((event) => event.type === "research_started");
  const terminal = job ? TERMINAL.includes(job.status) : false;
  const cityName = job?.card?.brief.city ?? started?.city ?? null;
  const city = findCity(cityName);
  const headline = city?.name ?? "行程研究";
  const stateText =
    job?.status === "failed"
      ? "研究未完成"
      : terminal
        ? "决策卡已生成"
        : "正在整理这座城";

  return (
    <main className="hg-page hg-research">
      <SiteNav variant="page" />

      <section
        className="hg-research-hero"
        style={city ? { backgroundImage: `url(${city.images[0]})` } : undefined}
      >
        <div className="hg-research-hero-inner">
          <p className="hg-eyebrow">{city?.en ?? "RESEARCH"}</p>
          <h1 className="hg-research-title">{headline}</h1>
          <p className="hg-research-sub">
            {stateText}
            {started?.city ? ` · ${started.city}` : ""}
            {job?.status === "partial" ? " · 部分可选来源缺失，卡片仍可用。" : ""}
          </p>
          {job ? (
            <span
              className={`hg-status ${
                job.source === "replay" ? "hg-status-replay" : ""
              }`}
            >
              {job.source === "replay" ? "演示快照" : "实时数据"}
            </span>
          ) : null}
        </div>
      </section>

      <div className="hg-research-body">
        {polling ? (
          <p className="hg-polling">实时进度连接中断，已切换为 2 秒轮询。</p>
        ) : null}
        {error ? (
          <div className="hg-form-error" role="alert">
            <strong>{error.message}</strong>
            {error.next ? <span>{error.next}</span> : null}
          </div>
        ) : null}

        {loading && !job ? <div className="hg-skeleton" /> : null}

        {job ? (
          <>
            {terminal ? (
              <details className="hg-steps-details">
                <summary>研究过程 · {job.steps.length} 步</summary>
                <StepProgress
                  steps={job.steps}
                  events={events}
                  status={job.status}
                />
              </details>
            ) : (
              <StepProgress steps={job.steps} events={events} status={job.status} />
            )}
            {job.status === "failed" ? (
              <FailurePanel
                error={job.error || "研究失败"}
                nextAction={job.next_action}
              />
            ) : null}
            {job.card ? (
              <DecisionCard card={job.card} status={job.status} titleAs="h2" />
            ) : null}
            {job.status === "ready" && !job.card ? (
              <div className="hg-form-error" role="alert">
                <strong>卡片缺失，请重新发起研究。</strong>
              </div>
            ) : null}
          </>
        ) : null}
      </div>
    </main>
  );
}
