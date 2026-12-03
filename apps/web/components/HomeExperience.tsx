"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import CityHero from "@/components/CityHero";
import TripBriefPanel from "@/components/TripBriefPanel";
import { CITY_CATALOG } from "@/lib/cities";
import { useTripBrief } from "@/lib/useTripBrief";

type Field = "dates" | "budget" | "party";

export default function HomeExperience() {
  const trip = useTripBrief();
  const [panelOpen, setPanelOpen] = useState(false);
  const [panelField, setPanelField] = useState<Field>("dates");
  const triggerRef = useRef<HTMLElement | null>(null);

  const cities = useMemo(() => {
    const available = CITY_CATALOG.filter(
      (item) => !trip.config || trip.config.cities.includes(item.name),
    );
    return available.length ? available : CITY_CATALOG;
  }, [trip.config]);

  const city = trip.form?.city ?? cities[0]?.id ?? "上海";

  const openPanel = useCallback((field: Field) => {
    triggerRef.current = document.activeElement as HTMLElement | null;
    setPanelField(field);
    setPanelOpen(true);
  }, []);

  const closePanel = useCallback(() => {
    setPanelOpen(false);
    const trigger = triggerRef.current;
    window.setTimeout(() => trigger?.focus(), 0);
  }, []);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("panel") === "1") {
      setPanelField("dates");
      setPanelOpen(true);
    }
  }, []);

  return (
    <>
      <CityHero
        cities={cities}
        city={city}
        onCityChange={trip.setCity}
        enabled={trip.loadState === "ready"}
        paused={panelOpen}
        values={
          trip.form
            ? {
                checkin: trip.form.checkin,
                checkout: trip.form.checkout,
                budget: trip.form.budget_per_night,
                party: trip.form.party,
              }
            : null
        }
        onOpenPanel={openPanel}
      />
      <TripBriefPanel
        controller={trip}
        open={panelOpen}
        field={panelField}
        onClose={closePanel}
      />
    </>
  );
}
