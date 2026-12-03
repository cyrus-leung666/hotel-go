"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { getConfig } from "@/lib/api";

export default function ExampleShareLink() {
  const [shareId, setShareId] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    getConfig()
      .then((config) => {
        if (active) setShareId(config.example_share_id);
      })
      .catch(() => {
        // The example link is optional; the page still works without the API.
      });
    return () => {
      active = false;
    };
  }, []);

  if (!shareId) return null;

  return (
    <p className="hg-example-link">
      <Link href={`/s/${shareId}`}>查看真实示例卡 →</Link>
    </p>
  );
}
