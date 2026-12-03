export interface CityCatalogItem {
  id: string;
  en: string;
  name: string;
  question: string;
  tag: string;
  images: string[];
}

export const CITY_CATALOG: CityCatalogItem[] = [
  {
    id: "上海",
    en: "SHANGHAI",
    name: "上海",
    question: "住进梧桐区，还是江景房？",
    tag: "梧桐区 · 外滩 · 陆家嘴",
    images: [
      "/cities/shanghai.jpg",
      "/cities/shanghai-2.jpg",
      "/cities/shanghai-3.jpg",
    ],
  },
  {
    id: "广州",
    en: "GUANGZHOU",
    name: "广州",
    question: "老城烟火，还是珠江新城？",
    tag: "老城 · 珠江新城 · 广州塔",
    images: [
      "/cities/guangzhou.jpg",
      "/cities/guangzhou-2.jpg",
      "/cities/guangzhou-3.jpg",
    ],
  },
  {
    id: "深圳",
    en: "SHENZHEN",
    name: "深圳",
    question: "看海，还是住进 CBD？",
    tag: "深圳湾 · 福田 · 南山",
    images: [
      "/cities/shenzhen.jpg",
      "/cities/shenzhen-2.jpg",
      "/cities/shenzhen-3.jpg",
    ],
  },
];

export function findCity(city?: string | null): CityCatalogItem | undefined {
  if (!city) return undefined;
  return CITY_CATALOG.find((item) => item.id === city || item.name === city);
}

export function cityHeroImage(city?: string | null): string | undefined {
  return findCity(city)?.images[0];
}
