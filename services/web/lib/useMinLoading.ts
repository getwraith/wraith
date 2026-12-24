"use client";
import { useEffect, useRef, useState } from "react";

/**
 * Keeps a loading state visible for at least `minMs` so fast responses do not
 * flash an empty state before content appears.
 */
export function useMinLoading(loading: boolean, minMs = 650): boolean {
  const [visible, setVisible] = useState(loading);
  const startedRef = useRef<number>(Date.now());

  useEffect(() => {
    if (loading) {
      startedRef.current = Date.now();
      setVisible(true);
      return;
    }
    const elapsed = Date.now() - startedRef.current;
    const remaining = Math.max(0, minMs - elapsed);
    if (remaining === 0) {
      setVisible(false);
      return;
    }
    const timer = window.setTimeout(() => setVisible(false), remaining);
    return () => window.clearTimeout(timer);
  }, [loading, minMs]);

  return visible;
}
