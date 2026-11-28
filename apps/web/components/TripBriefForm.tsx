"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import { ApiError, getConfig, startResearch } from "@/lib/api";
import type { ConfigResponse, TripBrief } from "@/lib/types";

type LoadState = "loading" | "ready" | "error";

export default function TripBriefForm() {
  const router = useRouter();
  const [config, setConfig] = useState<ConfigResponse | null>(null);
  const [form, setForm] = useState<TripBrief | null>(null);
  const [loadState, setLoadState] = useState<LoadState>("loading");
  const [error, setError] = useState<{ message: string; next?: string | null } | null>(
    null,
  );
  const [submitting, setSubmitting] = useState(false);

  async function load() {
    setLoadState("loading");
    setError(null);
    try {
      const next = await getConfig();
      setConfig(next);
      setForm(next.defaults);
      setLoadState("ready");
    } catch (exc) {
      setLoadState("error");
      setError({
        message:
          exc instanceof ApiError
            ? exc.message
            : "无法连接研究服务，请确认 API 已启动。",
        next: exc instanceof ApiError ? exc.nextAction : "运行 make web-api 后重试",
      });
    }
  }

  useEffect(() => {
    void load();
  }, []);

  function update(patch: Partial<TripBrief>) {
    setForm((prev) => (prev ? { ...prev, ...patch } : prev));
  }

  function togglePreference(preference: string) {
    setForm((prev) => {
      if (!prev) return prev;
      const selected = prev.preferences.includes(preference);
      return {
        ...prev,
        preferences: selected
          ? prev.preferences.filter((item) => item !== preference)
          : [...prev.preferences, preference],
      };
    });
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!form) return;
    setSubmitting(true);
    setError(null);
    try {
      const result = await startResearch({
        ...form,
        origin: form.origin || null,
        notes: form.notes ?? "",
      });
      router.push(`/research/${result.job_id}`);
    } catch (exc) {
      setError({
        message: exc instanceof ApiError ? exc.message : "提交失败，请稍后重试。",
        next: exc instanceof ApiError ? exc.nextAction : null,
      });
      setSubmitting(false);
    }
  }

  if (loadState === "loading") {
    return (
      <aside className="form-card" aria-busy="true">
        <p className="eyebrow">TRIP BRIEF</p>
        <h2 className="form-title">正在读取演示配置…</h2>
        <div className="skeleton" />
        <div className="skeleton short" />
      </aside>
    );
  }

  if (loadState === "error" || !form || !config) {
    return (
      <aside className="form-card">
        <p className="eyebrow">TRIP BRIEF</p>
        <h2 className="form-title">研究服务未连接</h2>
        <p className="form-error" role="alert">
          {error?.message}
        </p>
        {error?.next ? <p className="form-hint">{error.next}</p> : null}
        <button type="button" className="button-primary" onClick={() => void load()}>
          重试连接
        </button>
      </aside>
    );
  }

  const replay = config.mode === "replay";
  const nights = Math.max(
    0,
    Math.round(
      (new Date(form.checkout).getTime() - new Date(form.checkin).getTime()) /
        86400000,
    ),
  );

  return (
    <aside className="form-card">
      <div className="form-head">
        <p className="eyebrow">TRIP BRIEF</p>
        <span className={`mode-badge ${replay ? "mode-replay" : "mode-live"}`}>
          {replay ? "演示快照" : "实时数据"}
        </span>
      </div>
      <h2 className="form-title">告诉我这趟行程</h2>
      <p className="form-hint">
        {replay
          ? `使用 ${config.snapshot ?? "内置快照"}，日期固定为演示区间，结果可复现。`
          : "将调用实时酒店、天气、交通与网页来源。"}
      </p>

      <form onSubmit={submit}>
        <fieldset className="field">
          <legend>目的地</legend>
          <div className="segmented">
            {config.cities.map((city) => (
              <button
                key={city}
                type="button"
                className={city === form.city ? "is-selected" : ""}
                aria-pressed={city === form.city}
                onClick={() => update({ city })}
              >
                {city}
              </button>
            ))}
          </div>
        </fieldset>

        <div className="field-row">
          <label className="field">
            <span>入住</span>
            <input
              type="date"
              value={form.checkin}
              disabled={replay}
              onChange={(event) => update({ checkin: event.target.value })}
            />
          </label>
          <label className="field">
            <span>退房</span>
            <input
              type="date"
              value={form.checkout}
              disabled={replay}
              onChange={(event) => update({ checkout: event.target.value })}
            />
          </label>
        </div>

        <div className="field-row">
          <label className="field">
            <span>每晚预算</span>
            <div className="input-with-unit">
              <input
                type="number"
                min={100}
                max={10000}
                step={50}
                value={form.budget_per_night}
                onChange={(event) =>
                  update({ budget_per_night: Number(event.target.value) })
                }
              />
              <em>¥ / 晚</em>
            </div>
          </label>
          <label className="field">
            <span>同行人</span>
            <select
              value={form.party}
              onChange={(event) => update({ party: event.target.value })}
            >
              {config.parties.map((party) => (
                <option key={party} value={party}>
                  {party}
                </option>
              ))}
            </select>
          </label>
        </div>

        <fieldset className="field">
          <legend>最在意</legend>
          <div className="chips">
            {config.preferences.map((preference) => {
              const selected = form.preferences.includes(preference);
              return (
                <button
                  key={preference}
                  type="button"
                  className={`chip-toggle ${selected ? "is-selected" : ""}`}
                  aria-pressed={selected}
                  onClick={() => togglePreference(preference)}
                >
                  {preference}
                </button>
              );
            })}
          </div>
        </fieldset>

        <label className="field">
          <span>出发地（可选）</span>
          <input
            type="text"
            value={form.origin ?? ""}
            maxLength={100}
            placeholder="例如：虹桥机场"
            onChange={(event) => update({ origin: event.target.value })}
          />
        </label>

        <label className="field">
          <span>想去的地方 / 特殊要求（可选）</span>
          <textarea
            value={form.notes ?? ""}
            maxLength={500}
            rows={2}
            placeholder="例如：想去外滩和武康路，带老人不想走太多路"
            onChange={(event) => update({ notes: event.target.value })}
          />
        </label>

        {error ? (
          <div className="form-error" role="alert">
            <strong>{error.message}</strong>
            {error.next ? <span>{error.next}</span> : null}
          </div>
        ) : null}

        <button type="submit" className="button-primary submit" disabled={submitting}>
          {submitting ? "正在提交…" : `生成决策卡 · ${nights} 晚`}
        </button>
      </form>

      {config.example_share_id ? (
        <p className="example-link">
          <Link href={`/s/${config.example_share_id}`}>先看一张真实示例卡 →</Link>
        </p>
      ) : null}
    </aside>
  );
}
