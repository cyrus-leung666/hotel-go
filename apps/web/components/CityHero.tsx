"use client";

import { useCallback, useEffect, useState, type KeyboardEvent } from "react";

import type { CityCatalogItem } from "@/lib/cities";

const CITY_MS = 7000;
const IMG_MS = 3000;

interface BriefValues {
  checkin: string;
  checkout: string;
  budget: number;
  party: string;
}

interface CityHeroProps {
  cities: CityCatalogItem[];
  city: string;
  onCityChange: (city: string) => void;
  enabled: boolean;
  paused: boolean;
  values: BriefValues | null;
  onOpenPanel: (field: "dates" | "budget" | "party") => void;
}

function formatShortDate(value: string): string {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return "—";
  const [, month, day] = value.split("-");
  return `${month}.${day}`;
}

function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setReduced(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  return reduced;
}

export default function CityHero({
  cities,
  city,
  onCityChange,
  enabled,
  paused,
  values,
  onOpenPanel,
}: CityHeroProps) {
  const reducedMotion = useReducedMotion();
  const [autoPaused, setAutoPaused] = useState(false);
  const [hoverPaused, setHoverPaused] = useState(false);
  const [focusPaused, setFocusPaused] = useState(false);
  const [docHidden, setDocHidden] = useState(false);
  const [scrolled, setScrolled] = useState(false);
  const [imageIndexMap, setImageIndexMap] = useState<Record<string, number>>({});

  const currentIndex = Math.max(
    0,
    cities.findIndex((item) => item.id === city),
  );
  const current = cities[currentIndex];
  const imageIndex = current ? (imageIndexMap[current.id] ?? 0) : 0;

  useEffect(() => {
    const onVisibility = () => setDocHidden(document.hidden);
    onVisibility();
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, []);

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 20);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  useEffect(() => {
    if (!current) return;
    setImageIndexMap((prev) =>
      prev[current.id] === 0 ? prev : { ...prev, [current.id]: 0 },
    );
  }, [current]);

  const advanceImage = useCallback(() => {
    if (!current) return;
    setImageIndexMap((prev) => ({
      ...prev,
      [current.id]: ((prev[current.id] ?? 0) + 1) % current.images.length,
    }));
  }, [current]);

  useEffect(() => {
    if (
      !enabled ||
      reducedMotion ||
      paused ||
      hoverPaused ||
      focusPaused ||
      docHidden ||
      scrolled
    ) {
      return;
    }
    const id = window.setInterval(advanceImage, IMG_MS);
    return () => window.clearInterval(id);
  }, [
    enabled,
    reducedMotion,
    paused,
    hoverPaused,
    focusPaused,
    docHidden,
    scrolled,
    advanceImage,
  ]);

  useEffect(() => {
    if (
      !enabled ||
      reducedMotion ||
      autoPaused ||
      paused ||
      hoverPaused ||
      focusPaused ||
      docHidden ||
      scrolled ||
      cities.length < 2 ||
      !current
    ) {
      return;
    }
    const timer = window.setTimeout(() => {
      const index = cities.findIndex((item) => item.id === current.id);
      const next = cities[(index + 1) % cities.length];
      if (!next) return;
      setImageIndexMap((prev) => ({ ...prev, [next.id]: 0 }));
      onCityChange(next.id);
    }, CITY_MS);
    return () => window.clearTimeout(timer);
  }, [
    enabled,
    reducedMotion,
    autoPaused,
    paused,
    hoverPaused,
    focusPaused,
    docHidden,
    scrolled,
    cities,
    current,
    onCityChange,
  ]);

  const selectCity = useCallback(
    (id: string) => {
      if (!enabled) return;
      setAutoPaused(true);
      setImageIndexMap((prev) => ({ ...prev, [id]: 0 }));
      if (current && id !== current.id) onCityChange(id);
    },
    [enabled, current, onCityChange],
  );

  function handleKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
    if (cities.length < 2) return;
    event.preventDefault();
    const delta = event.key === "ArrowRight" ? 1 : -1;
    const next = cities[
      (currentIndex + delta + cities.length) % cities.length
    ];
    if (next) selectCity(next.id);
  }

  if (!current) return null;

  const dates = values
    ? `${formatShortDate(values.checkin)} → ${formatShortDate(values.checkout)}`
    : "—";
  const budget = values ? `¥${values.budget.toLocaleString("zh-CN")}` : "—";
  const party = values?.party ?? "—";

  const pauseHover = {
    onMouseEnter: () => setHoverPaused(true),
    onMouseLeave: () => setHoverPaused(false),
  };

  return (
    <section
      className="hg-hero"
      id="top"
      onKeyDown={handleKeyDown}
      onFocusCapture={() => setFocusPaused(true)}
      onBlurCapture={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
          setFocusPaused(false);
        }
      }}
    >
      <div className="hg-stage" aria-hidden="true">
        {cities.map((item, sceneIndex) => {
          const activeImage = sceneIndex === currentIndex ? imageIndex : 0;
          return (
            <div
              key={item.id}
              className={`hg-scene ${sceneIndex === currentIndex ? "is-active" : ""}`}
            >
              {item.images.map((src, index) => (
                <img
                  key={src}
                  src={src}
                  alt=""
                  className={index === activeImage ? "is-active" : ""}
                  loading={sceneIndex === 0 && index === 0 ? "eager" : "lazy"}
                  draggable={false}
                />
              ))}
            </div>
          );
        })}
      </div>
      <div className="hg-vignette" aria-hidden="true" />

      <div className="hg-hero-copy">
        <p className="hg-eyebrow">{current.en}</p>
        <h1 className="hg-city-name">{current.name}</h1>
        <p className="hg-question">{current.question}</p>

        <div className="hg-brief" aria-label="快速行程简报" {...pauseHover}>
          <button
            type="button"
            className="hg-brief-field"
            onClick={() => onOpenPanel("dates")}
          >
            <span>日期</span>
            <strong>{dates}</strong>
          </button>
          <button
            type="button"
            className="hg-brief-field"
            onClick={() => onOpenPanel("budget")}
          >
            <span>每晚预算</span>
            <strong>{budget}</strong>
          </button>
          <button
            type="button"
            className="hg-brief-field"
            onClick={() => onOpenPanel("party")}
          >
            <span>同行人</span>
            <strong>{party}</strong>
          </button>
          <button
            type="button"
            className="hg-cta hg-brief-cta"
            onClick={() => onOpenPanel("dates")}
          >
            生成决策卡
            <svg viewBox="0 0 20 20" fill="none" aria-hidden="true">
              <path
                d="M4 10h11M11 5l5 5-5 5"
                stroke="currentColor"
                strokeWidth="1.6"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </button>
        </div>
      </div>

      <div
        className="hg-city-row"
        role="group"
        aria-label="切换城市"
        {...pauseHover}
      >
        {cities.map((item) => (
          <button
            key={item.id}
            type="button"
            className={`hg-city-card ${item.id === current.id ? "is-active" : ""}`}
            aria-label={`切换到${item.name}`}
            aria-current={item.id === current.id ? "true" : undefined}
            onClick={() => selectCity(item.id)}
          >
            <img
              src={item.images[0]}
              alt={`${item.name}城市景观`}
              loading={item.id === current.id ? "eager" : "lazy"}
            />
            <span className="hg-card-copy">
              <span className="hg-card-en">{item.en}</span>
              <span className="hg-card-name">{item.name}</span>
              <span className="hg-card-tag">{item.tag}</span>
            </span>
          </button>
        ))}
      </div>

      <div className="hg-grain" aria-hidden="true" />
    </section>
  );
}
