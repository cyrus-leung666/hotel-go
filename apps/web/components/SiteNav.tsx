"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

export default function SiteNav({
  variant = "home",
}: {
  variant?: "home" | "page";
}) {
  const [scrolled, setScrolled] = useState(false);

  useEffect(() => {
    if (variant !== "home") return;
    const onScroll = () => setScrolled(window.scrollY > 24);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, [variant]);

  return (
    <header
      className={`hg-nav ${variant === "page" ? "hg-nav-page" : ""} ${
        scrolled ? "is-scrolled" : ""
      }`}
    >
      <Link className="hg-brand" href="/" aria-label="Hotel Go 首页">
        HOTEL GO
      </Link>
      {variant === "home" ? (
        <nav className="hg-nav-links" aria-label="主导航">
          <a href="#how">如何工作</a>
          <a href="#example">示例卡</a>
          <Link href="/sources">数据来源</Link>
        </nav>
      ) : (
        <Link className="hg-nav-back" href="/">
          ← 新建行程
        </Link>
      )}
    </header>
  );
}
