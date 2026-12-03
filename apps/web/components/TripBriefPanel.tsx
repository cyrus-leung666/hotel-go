"use client";

import Link from "next/link";
import { useEffect, useRef } from "react";

import DateField from "@/components/DateField";
import type { TripBriefController } from "@/lib/useTripBrief";

type Field = "dates" | "budget" | "party";

interface TripBriefPanelProps {
  controller: TripBriefController;
  open: boolean;
  field: Field;
  onClose: () => void;
}

export default function TripBriefPanel({
  controller,
  open,
  field,
  onClose,
}: TripBriefPanelProps) {
  const panelRef = useRef<HTMLElement>(null);
  const {
    config,
    form,
    source,
    loadState,
    error,
    submitting,
    today,
    maxDate,
    replayDates,
    replayUsable,
    dateError,
    replayMismatch,
    nights,
    checkoutMin,
    update,
    setCity,
    togglePreference,
    chooseSource,
    changeCheckin,
    submit,
    retry,
  } = controller;

  useEffect(() => {
    if (!open) return;
    const timer = window.setTimeout(() => {
      const root = panelRef.current;
      if (!root) return;
      const selector =
        field === "dates"
          ? 'input[aria-label="入住"]'
          : field === "budget"
            ? "#hg-budget-input"
            : "#hg-party-grid .is-selected";
      const target =
        root.querySelector<HTMLElement>(selector) ??
        root.querySelector<HTMLElement>('input[aria-label="入住"]');
      target?.focus();
    }, 420);
    return () => window.clearTimeout(timer);
  }, [open, field, loadState]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
        return;
      }
      if (event.key !== "Tab") return;
      const root = panelRef.current;
      if (!root) return;
      const focusables = Array.from(
        root.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
        ),
      ).filter((element) => element.offsetParent !== null);
      if (!focusables.length) return;
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  return (
    <div
      className={`hg-panel-wrap ${open ? "is-open" : ""}`}
      aria-hidden={!open}
      inert={!open}
    >
      <div className="hg-panel-scrim" onClick={onClose} aria-hidden="true" />
      <aside
        ref={panelRef}
        className="hg-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby="hg-panel-title"
      >
        <header className="hg-panel-head">
          <h2 id="hg-panel-title">行程简报</h2>
          <button
            type="button"
            className="hg-icon-btn"
            onClick={onClose}
            aria-label="关闭行程简报"
          >
            <svg viewBox="0 0 16 16" fill="none" aria-hidden="true">
              <path
                d="m4 4 8 8M12 4l-8 8"
                stroke="currentColor"
                strokeWidth="1.5"
                strokeLinecap="round"
              />
            </svg>
          </button>
        </header>

        {loadState === "loading" ? (
          <div className="hg-panel-body">
            <p className="hg-panel-title-note">正在读取演示配置…</p>
            <div className="hg-skeleton" />
            <div className="hg-skeleton short" />
          </div>
        ) : loadState === "error" || !form || !config ? (
          <div className="hg-panel-body">
            <p className="hg-panel-title-note">研究服务未连接</p>
            <div className="hg-form-error" role="alert">
              <strong>{error?.message ?? "无法连接研究服务。"}</strong>
              {error?.next ? <span>{error.next}</span> : null}
            </div>
            <button type="button" className="hg-cta" onClick={() => void retry()}>
              重试连接
            </button>
          </div>
        ) : (
          <>
            <form className="hg-panel-body" onSubmit={submit}>
              <div className="hg-field-group">
                <div className="hg-panel-mode-row">
                  <span className="hg-field-label">数据模式</span>
                  <div className="hg-mode-switch" role="group" aria-label="数据模式">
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
                      onClick={() => chooseSource("live")}
                    >
                      实时数据
                    </button>
                  </div>
                </div>
                <p className="hg-field-hint">
                  {source === "replay" && replayDates
                    ? `演示快照覆盖 ${replayDates.checkin} → ${replayDates.checkout}；其他日期请切换实时数据。`
                    : config.live_available
                      ? "实时数据会调用 SerpApi / DeepSeek 等外部服务，按量计费。"
                      : "未配置 live key，当前只能使用演示快照。"}
                </p>
              </div>

              <div className="hg-field-group">
                <span className="hg-field-label">城市</span>
                <div className="hg-segmented" role="group" aria-label="选择城市">
                  {config.cities.map((city) => (
                    <button
                      key={city}
                      type="button"
                      className={city === form.city ? "is-selected" : ""}
                      aria-pressed={city === form.city}
                      onClick={() => setCity(city)}
                    >
                      {city}
                    </button>
                  ))}
                </div>
              </div>

              <div className="hg-field-group">
                <span className="hg-field-label">日期</span>
                <div className="hg-two-col">
                  <DateField
                    label="入住"
                    value={form.checkin}
                    min={today}
                    max={maxDate}
                    onChange={changeCheckin}
                  />
                  <DateField
                    label="退房"
                    value={form.checkout}
                    min={checkoutMin}
                    max={maxDate}
                    onChange={(value) => update({ checkout: value })}
                  />
                </div>
                <p className="hg-field-hint">
                  演示日期；正式版会默认落在可回放快照范围内。
                </p>
              </div>

              <div className="hg-field-group">
                <label className="hg-field-label" htmlFor="hg-budget-input">
                  每晚预算
                </label>
                <div className="hg-input-unit">
                  <input
                    id="hg-budget-input"
                    className="hg-input"
                    type="number"
                    min={100}
                    max={10000}
                    step={50}
                    value={form.budget_per_night}
                    onChange={(event) =>
                      update({ budget_per_night: Number(event.target.value) })
                    }
                  />
                  <span aria-hidden="true">¥ / 晚</span>
                </div>
              </div>

              <div className="hg-field-group">
                <span className="hg-field-label">同行人</span>
                <div
                  className="hg-party-grid"
                  id="hg-party-grid"
                  role="group"
                  aria-label="同行人"
                >
                  {config.parties.map((party) => (
                    <button
                      key={party}
                      type="button"
                      className={`hg-chip ${party === form.party ? "is-selected" : ""}`}
                      aria-pressed={party === form.party}
                      onClick={() => update({ party })}
                    >
                      {party}
                    </button>
                  ))}
                </div>
              </div>

              <div className="hg-field-group">
                <span className="hg-field-label">最在意</span>
                <div className="hg-chips" role="group" aria-label="偏好">
                  {config.preferences.map((preference) => {
                    const selected = form.preferences.includes(preference);
                    return (
                      <button
                        key={preference}
                        type="button"
                        className={`hg-chip ${selected ? "is-selected" : ""}`}
                        aria-pressed={selected}
                        onClick={() => togglePreference(preference)}
                      >
                        {preference}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="hg-field-group">
                <label className="hg-field-label" htmlFor="hg-origin-input">
                  出发地 <span className="hg-label-optional">可选</span>
                </label>
                <input
                  id="hg-origin-input"
                  className="hg-input"
                  type="text"
                  value={form.origin ?? ""}
                  maxLength={100}
                  placeholder="虹桥机场、广州南站，或具体地点"
                  onChange={(event) => update({ origin: event.target.value })}
                />
              </div>

              <div className="hg-field-group">
                <label className="hg-field-label" htmlFor="hg-notes-input">
                  想去的地方 / 特殊要求{" "}
                  <span className="hg-label-optional">可选</span>
                </label>
                <textarea
                  id="hg-notes-input"
                  className="hg-textarea"
                  value={form.notes ?? ""}
                  maxLength={500}
                  rows={2}
                  placeholder="外滩、武康路；带父母，希望房间安静"
                  onChange={(event) => update({ notes: event.target.value })}
                />
              </div>

              {dateError ? (
                <p className="hg-form-error" role="alert">
                  {dateError}
                </p>
              ) : null}

              {replayMismatch ? (
                <div className="hg-form-warning" role="alert">
                  <span>
                    演示快照只覆盖 {replayDates?.checkin} →{" "}
                    {replayDates?.checkout}。
                  </span>
                  {config.live_available ? (
                    <button
                      type="button"
                      className="hg-inline-button"
                      onClick={() => chooseSource("live")}
                    >
                      切换到实时数据
                    </button>
                  ) : (
                    <span>配置 live key 后才能自定义日期。</span>
                  )}
                  <button
                    type="button"
                    className="hg-inline-button"
                    onClick={() => chooseSource("replay")}
                  >
                    恢复快照日期
                  </button>
                </div>
              ) : null}

              {error ? (
                <div className="hg-form-error" role="alert">
                  <strong>{error.message}</strong>
                  {error.next ? <span>{error.next}</span> : null}
                </div>
              ) : null}

              <button type="submit" className="hg-visually-hidden" tabIndex={-1}>
                生成决策卡
              </button>
            </form>

            <footer className="hg-panel-foot">
              <button
                type="button"
                className="hg-cta"
                onClick={() => {
                  const formElement = panelRef.current?.querySelector("form");
                  formElement?.requestSubmit();
                }}
                disabled={submitting || Boolean(dateError) || replayMismatch}
              >
                {submitting ? "正在提交…" : `生成决策卡 · ${nights} 晚`}
              </button>
              {config.example_share_id ? (
                <p>
                  <Link href={`/s/${config.example_share_id}`}>
                    先看一张真实示例卡 →
                  </Link>
                </p>
              ) : (
                <p>演示稿 · 提交后进入研究页</p>
              )}
            </footer>
          </>
        )}
      </aside>
    </div>
  );
}
