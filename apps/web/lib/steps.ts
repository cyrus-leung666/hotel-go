export const STEP_ORDER = [
  "hotels",
  "weather",
  "traffic",
  "events",
  "web_1",
  "web_2",
  "page_1",
  "page_2",
  "page_3",
  "synthesize",
] as const;

const LABELS: Record<string, string> = {
  hotels: "酒店价格",
  weather: "天气",
  traffic: "交通",
  events: "活动",
  synthesize: "AI 综合",
};

export function stepSortKey(step: string): number {
  const fixed: Record<string, number> = {
    hotels: 0,
    weather: 1,
    traffic: 2,
    events: 3,
    synthesize: 90,
  };
  if (step in fixed) return fixed[step];
  if (step.startsWith("web_")) return 10 + (Number(step.slice(4)) || 0);
  if (step.startsWith("page_")) return 20 + (Number(step.slice(5)) || 0);
  return 100;
}

export function stepLabel(step: string): string {
  if (LABELS[step]) return LABELS[step];
  if (step.startsWith("page_")) return `正文抽取 ${step.slice(5)}`;
  if (step.startsWith("web_")) return `网页搜索 ${step.slice(4)}`;
  return step;
}
