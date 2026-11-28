"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import DateField from "@/components/DateField";
import { ApiError, getConfig, startResearch } from "@/lib/api";
import type { ConfigResponse, TripBrief } from "@/lib/types";

type LoadState = "loading" | "ready" | "error";
type Source = "replay" | "live";

const MAX_LEAD_DAYS = 60;

function pad(value: number): string {
  return String(value).padStart(2, "0");
}

function todayIso(): string {
  const now = new Date();
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

function addDays(iso: string, days: number): string {
  const [year, month, day] = iso.split("-").map(Number);
  const date = new Date(Date.UTC(year, month - 1, day + days));
  return `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(
    date.getUTCDate(),
  )}`;
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

function validateDates(
  form: TripBrief,
  today: string,
  maxDate: string,
): string | null {
  if (!ISO_DATE.test(form.checkin) || !ISO_DATE.test(form.checkout)) {
    return "请选择完整的入住和退房日期（YYYY-MM-DD）。";
  }
  if (form.checkin < today) return "入住日期不能早于今天。";
  if (form.checkout <= form.checkin) return "退房日期必须晚于入住日期。";
  if (form.checkout > maxDate) return `日期需在 ${MAX_LEAD_DAYS} 天内。`;
  return null;
}

export default function TripBriefForm() {
  const router = useRouter();
  const [config, setConfig] = useState<ConfigResponse | null>(null);
  const [form, setForm] = useState<TripBrief | null>(null);
  const [source, setSource] = useState<Source>("replay");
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
      const today = todayIso();
      const snapshotUsable = Boolean(
        next.replay_dates && next.replay_dates.checkin >= today,
      );
      const initialSource: Source =
        next.live_available && (next.mode === "live" || !snapshotUsable)
          ? "live"
          : "replay";
      const initialBrief =
        initialSource === "replay" && next.replay_dates
          ? { ...next.defaults, ...next.replay_dates }
          : next.defaults;
      setConfig(next);
      setForm(initialBrief);
      setSource(initialSource);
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

  function chooseSource(nextSource: Source) {
    if (!config) return;
    if (nextSource === "live" && !config.live_available) return;
    if (nextSource === "replay" && !config.replay_dates) return;
    setSource(nextSource);
    setError(null);
    if (nextSource === "replay" && config.replay_dates) {
      update({
        checkin: config.replay_dates.checkin,
        checkout: config.replay_dates.checkout,
      });
    }
  }

  function changeCheckin(value: string) {
    setForm((prev) => {
      if (!prev) return prev;
      const next = { ...prev, checkin: value };
      if (value && next.checkout <= value) {
        next.checkout = addDays(value, 1);
      }
      return next;
    });
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!form || !config) return;
    const today = todayIso();
    const maxDate = addDays(today, MAX_LEAD_DAYS);
    const validation = validateDates(form, today, maxDate);
    if (validation) {
      setError({ message: validation });
      return;
    }
    if (
      source === "replay" &&
      config.replay_dates &&
      (form.checkin !== config.replay_dates.checkin ||
        form.checkout !== config.replay_dates.checkout)
    ) {
      setError({
        message: "演示快照只覆盖固定日期，无法自定义。",
        next: "切换到实时数据，或恢复快照日期。",
      });
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const result = await startResearch(
        {
          ...form,
          origin: form.origin || null,
          notes: form.notes ?? "",
        },
        source,
      );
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

  const today = todayIso();
  const maxDate = addDays(today, MAX_LEAD_DAYS);
  const replayDates = config.replay_dates;
  const replayUsable = Boolean(replayDates && replayDates.checkin >= today);
  const dateError = validateDates(form, today, maxDate);
  const replayMismatch = Boolean(
    source === "replay" &&
      replayDates &&
      (form.checkin !== replayDates.checkin || form.checkout !== replayDates.checkout),
  );
  const nightsRaw = Math.round(
    (new Date(form.checkout).getTime() - new Date(form.checkin).getTime()) /
      86400000,
  );
  const nights = Number.isFinite(nightsRaw) ? Math.max(0, nightsRaw) : 0;
  const checkoutMin = ISO_DATE.test(form.checkin)
    ? addDays(form.checkin, 1)
    : addDays(today, 1);

  return (
    <aside className="form-card">
      <div className="form-head">
        <p className="eyebrow">TRIP BRIEF</p>
        <div className="mode-switch" role="group" aria-label="数据模式">
          <button
            type="button"
            className={source === "replay" ? "is-selected" : ""}
            aria-pressed={source === "replay"}
            disabled={!replayUsable}
            onClick={() => chooseSource("replay")}
          >
            演示快照
          </button>
          <button
            type="button"
            className={source === "live" ? "is-selected" : ""}
            aria-pressed={source === "live"}
            disabled={!config.live_available}
            title={
              config.live_available
                ? "调用实时 SerpApi / DeepSeek"
                : "未配置 live key"
            }
            onClick={() => chooseSource("live")}
          >
            实时数据
          </button>
        </div>
      </div>
      <h2 className="form-title">告诉我这趟行程</h2>
      <p className="form-hint">
        {source === "replay" && replayDates
          ? `演示快照覆盖 ${replayDates.checkin} → ${replayDates.checkout}；其他日期请切换实时数据。`
          : config.live_available
            ? "实时数据会调用 SerpApi / DeepSeek 等外部服务，按量计费。"
            : "未配置 live key，当前只能使用演示快照。"}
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
            <DateField
              label="入住"
              value={form.checkin}
              min={today}
              max={maxDate}
              onChange={changeCheckin}
            />
          </label>
          <label className="field">
            <span>退房</span>
            <DateField
              label="退房"
              value={form.checkout}
              min={checkoutMin}
              max={maxDate}
              onChange={(value) => update({ checkout: value })}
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

        {dateError ? (
          <p className="form-error" role="alert">
            {dateError}
          </p>
        ) : null}

        {replayMismatch ? (
          <div className="form-warning" role="alert">
            <span>
              演示快照只覆盖{" "}
              {replayDates?.checkin} → {replayDates?.checkout}。
            </span>
            {config.live_available ? (
              <button
                type="button"
                className="inline-button"
                onClick={() => chooseSource("live")}
              >
                切换到实时数据
              </button>
            ) : (
              <span>配置 live key 后才能自定义日期。</span>
            )}
            <button
              type="button"
              className="inline-button"
              onClick={() => chooseSource("replay")}
            >
              恢复快照日期
            </button>
          </div>
        ) : null}

        {error ? (
          <div className="form-error" role="alert">
            <strong>{error.message}</strong>
            {error.next ? <span>{error.next}</span> : null}
          </div>
        ) : null}

        <button
          type="submit"
          className="button-primary submit"
          disabled={submitting || Boolean(dateError) || replayMismatch}
        >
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
