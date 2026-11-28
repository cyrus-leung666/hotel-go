export type JobStatus =
  | "queued"
  | "researching"
  | "ready"
  | "partial"
  | "failed";

export type PriceStatus = "live" | "cached" | "stale" | "unavailable";

export type SSEEventType =
  | "research_started"
  | "step_started"
  | "step_finished"
  | "card_ready"
  | "research_failed";

export interface TripBrief {
  city: string;
  checkin: string;
  checkout: string;
  budget_per_night: number;
  party: string;
  preferences: string[];
  origin?: string | null;
  notes?: string;
}

export interface ConfigResponse {
  mode: "replay" | "live";
  snapshot: string | null;
  model: string;
  cities: string[];
  parties: string[];
  preferences: string[];
  defaults: TripBrief;
  example_share_id: string | null;
  live_available: boolean;
  replay_dates: { checkin: string; checkout: string } | null;
}

export interface StepPayload {
  step: string;
  status: string;
  latency_ms?: number;
  error?: string;
  retryable?: boolean;
  next_action?: string | null;
}

export interface CardHotel {
  hotel_id: string;
  name: string;
  area?: string;
  rating: number;
  review_count: number;
  price_cny: number | null;
  price_status: PriceStatus;
  fetched_at: string;
  price_source: string;
  distance_to_anchor_km?: number | null;
  anchor?: string | null;
  breakfast?: boolean | null;
  cancelable?: boolean | null;
  reasons: string[];
  tradeoffs: string[];
  evidence_ids: string[];
  booking_url: string;
}

export interface CardContextBlock {
  summary?: string;
  source?: string;
  source_id?: string;
  fetched_at?: string;
}

export interface DecisionCard {
  card_id: string;
  share_id: string;
  brief: TripBrief;
  hotels: CardHotel[];
  why_not: { name: string; reason: string }[];
  context: Record<string, CardContextBlock>;
  recommendation: {
    budget_pick?: string | null;
    location_pick?: string | null;
    summary?: string | null;
  };
  sources: {
    id: string;
    kind: string;
    title: string;
    url?: string;
    fetched_at?: string;
  }[];
  disclaimer: string;
  generated_at: string;
  model: string;
  cost_cny: number;
}

export interface JobResponse {
  job_id: string;
  status: JobStatus;
  source: string;
  snapshot: string | null;
  steps: StepPayload[];
  card: DecisionCard | null;
  share_id: string | null;
  error: string | null;
  next_action: string | null;
  created_at: string;
  updated_at: string;
}

export interface ShareResponse {
  card: DecisionCard;
  status: JobStatus;
  generated_at: string | null;
  model: string | null;
  cost_cny: number | null;
}

export interface ApiErrorBody {
  error: string;
  message: string;
  next_action?: string | null;
}

export interface SSEEvent {
  type: SSEEventType;
  id?: number;
  step?: string;
  status?: string;
  latency_ms?: number;
  error?: string;
  reason?: string;
  retryable?: boolean;
  next_action?: string | null;
  card_id?: string;
  share_id?: string;
  city?: string;
}
