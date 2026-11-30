import { useCallback, useRef } from "react";

/** Leading-edge click throttle: runs the first click immediately and drops clicks in the cooldown window. */
export function useClickThrottle<Args extends unknown[]>(
  callback: (...args: Args) => void,
  cooldownMs = 400,
): (...args: Args) => void {
  const lastClickAtRef = useRef(Number.NEGATIVE_INFINITY);
  const callbackRef = useRef(callback);
  callbackRef.current = callback;

  return useCallback(
    (...args: Args) => {
      const now = Date.now();
      if (now - lastClickAtRef.current < cooldownMs) return;
      lastClickAtRef.current = now;
      callbackRef.current(...args);
    },
    [cooldownMs],
  );
}
