"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import { ApiError, getConfig, startResearch } from "@/lib/api";
import type { ConfigResponse, TripBrief } from "@/lib/types";

export type LoadState = "loading" | "ready" | "error";
export type Source = "replay" | "live";

const MAX_LEAD_DAYS = 60;
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

function pad(value: number): string {
  return String(value).padStart(2, "0");
}

export function todayIso(): string {
  const now = new Date();
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

export function addDays(iso: string, days: number): string {
  const [year, month, day] = iso.split("-").map(Number);
  const date = new Date(Date.UTC(year, month - 1, day + days));
  return `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(
    date.getUTCDate(),
  )}`;
}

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

export function useTripBrief() {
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

  function setCity(city: string) {
    setForm((prev) => {
      if (!prev) return prev;
      if (config && !config.cities.includes(city)) return prev;
      return { ...prev, city };
    });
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

  const today = todayIso();
  const maxDate = addDays(today, MAX_LEAD_DAYS);
  const replayDates = config?.replay_dates ?? null;
  const replayUsable = Boolean(replayDates && replayDates.checkin >= today);
  const dateError = form ? validateDates(form, today, maxDate) : null;
  const replayMismatch = Boolean(
    form &&
      source === "replay" &&
      replayDates &&
      (form.checkin !== replayDates.checkin ||
        form.checkout !== replayDates.checkout),
  );
  const nightsRaw = form
    ? Math.round(
        (new Date(form.checkout).getTime() - new Date(form.checkin).getTime()) /
          86400000,
      )
    : 0;
  const nights = Number.isFinite(nightsRaw) ? Math.max(0, nightsRaw) : 0;
  const checkoutMin = form && ISO_DATE.test(form.checkin)
    ? addDays(form.checkin, 1)
    : addDays(today, 1);

  return {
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
    retry: load,
  };
}

export type TripBriefController = ReturnType<typeof useTripBrief>;
