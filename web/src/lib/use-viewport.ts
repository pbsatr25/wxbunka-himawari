"use client";

import { useSyncExternalStore } from "react";

export type Viewport = "phone" | "tablet" | "desktop";

const queries = () => [matchMedia("(min-width: 768px)"), matchMedia("(min-width: 1280px)")];

function subscribe(update: () => void) {
  const lists = queries();
  lists.forEach((list) => list.addEventListener("change", update));
  return () => lists.forEach((list) => list.removeEventListener("change", update));
}

/** Null while the page is prerendered, when the size of the screen is unknown. */
export function useViewport(): Viewport | null {
  return useSyncExternalStore<Viewport | null>(
    subscribe,
    () => {
      const [tablet, desktop] = queries();
      return desktop.matches ? "desktop" : tablet.matches ? "tablet" : "phone";
    },
    () => null,
  );
}
