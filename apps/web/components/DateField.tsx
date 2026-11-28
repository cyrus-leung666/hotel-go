"use client";

import { useRef } from "react";

interface DateFieldProps {
  label: string;
  value: string;
  min?: string;
  max?: string;
  onChange: (value: string) => void;
}

function maskDate(digits: string): string {
  const raw = digits.replace(/\D/g, "").slice(0, 8);
  if (raw.length <= 4) return raw;
  if (raw.length <= 6) return `${raw.slice(0, 4)}-${raw.slice(4)}`;
  return `${raw.slice(0, 4)}-${raw.slice(4, 6)}-${raw.slice(6, 8)}`;
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

export default function DateField({
  label,
  value,
  min,
  max,
  onChange,
}: DateFieldProps) {
  const pickerRef = useRef<HTMLInputElement>(null);
  const pickerValue = ISO_DATE.test(value) ? value : "";

  function openPicker() {
    const picker = pickerRef.current;
    if (!picker) return;
    try {
      if (typeof picker.showPicker === "function") {
        picker.showPicker();
      } else {
        picker.click();
      }
    } catch {
      picker.click();
    }
  }

  return (
    <div className="date-field">
      <input
        type="text"
        inputMode="numeric"
        autoComplete="off"
        spellCheck={false}
        placeholder="YYYY-MM-DD"
        maxLength={10}
        value={value}
        onFocus={(event) => {
          const input = event.currentTarget;
          window.setTimeout(() => input.select(), 0);
        }}
        onClick={(event) => event.currentTarget.select()}
        onChange={(event) => onChange(maskDate(event.target.value))}
        aria-label={label}
      />
      <button
        type="button"
        className="date-picker-btn"
        aria-label={`打开${label}日历`}
        onClick={openPicker}
      >
        <svg
          width="15"
          height="15"
          viewBox="0 0 16 16"
          fill="none"
          aria-hidden="true"
        >
          <rect x="2.5" y="3.5" width="11" height="10" stroke="currentColor" />
          <path d="M2.5 6.5h11M5.5 2v3M10.5 2v3" stroke="currentColor" />
        </svg>
      </button>
      <input
        ref={pickerRef}
        type="date"
        className="date-picker-native"
        tabIndex={-1}
        aria-hidden="true"
        value={pickerValue}
        min={min}
        max={max}
        onChange={(event) => {
          if (event.target.value) onChange(event.target.value);
        }}
      />
    </div>
  );
}
