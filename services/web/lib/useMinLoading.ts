"use client";

/**
 * Loading indicator passthrough. Skeletons only render while a request is
 * actually in flight — no artificial minimum display time.
 */
export function useMinLoading(loading: boolean, _minMs = 0): boolean {
  return loading;
}
