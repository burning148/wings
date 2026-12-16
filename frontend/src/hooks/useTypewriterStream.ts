import { useCallback, useEffect, useRef, useState } from "react";

function prefersReducedMotion(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

export interface TypewriterStreamHandle {
  displayedText: string;
  isAnimating: boolean;
  enqueueDelta: (chunk: string) => void;
  finishWithFinalText: (finalText: string, onComplete: () => void) => void;
  reset: () => void;
}

/**
 * 60fps requestAnimationFrame typewriter queue with adaptive catch-up pacing.
 * Avoids React 19 automatic batching collapsing burst SSE deltas into a single paint.
 */
export function useTypewriterStream(): TypewriterStreamHandle {
  const [displayedText, setDisplayedText] = useState("");
  const [isAnimating, setIsAnimating] = useState(false);

  const targetCodePointsRef = useRef<string[]>([]);
  const renderedCountRef = useRef<number>(0);
  const rafIdRef = useRef<number | null>(null);
  const finishCallbackRef = useRef<(() => void) | null>(null);
  const finishTriggeredRef = useRef<boolean>(false);

  const cancelRaf = useCallback(() => {
    if (rafIdRef.current !== null) {
      window.cancelAnimationFrame(rafIdRef.current);
      rafIdRef.current = null;
    }
  }, []);

  const triggerFinishIfPending = useCallback(() => {
    if (finishCallbackRef.current && !finishTriggeredRef.current) {
      finishTriggeredRef.current = true;
      const cb = finishCallbackRef.current;
      finishCallbackRef.current = null;
      cb();
    }
  }, []);

  const scheduleTick = useCallback(() => {
    if (rafIdRef.current !== null) {
      return;
    }
    const tick = () => {
      const total = targetCodePointsRef.current.length;
      const current = renderedCountRef.current;
      const pending = total - current;

      if (pending > 0) {
        const charsPerFrame =
          pending > 240 ? Math.ceil(pending / 10) : Math.max(1, Math.ceil(pending / 14));
        const nextCount = Math.min(total, current + charsPerFrame);
        renderedCountRef.current = nextCount;
        setDisplayedText(targetCodePointsRef.current.slice(0, nextCount).join(""));

        if (nextCount < total) {
          rafIdRef.current = window.requestAnimationFrame(tick);
          return;
        }
      }

      rafIdRef.current = null;
      setIsAnimating(false);
      triggerFinishIfPending();
    };

    setIsAnimating(true);
    rafIdRef.current = window.requestAnimationFrame(tick);
  }, [triggerFinishIfPending]);

  const enqueueDelta = useCallback(
    (chunk: string) => {
      if (!chunk) {
        return;
      }
      const nextPoints = Array.from(chunk);
      targetCodePointsRef.current.push(...nextPoints);

      if (prefersReducedMotion()) {
        cancelRaf();
        renderedCountRef.current = targetCodePointsRef.current.length;
        setDisplayedText(targetCodePointsRef.current.join(""));
        setIsAnimating(false);
        return;
      }

      scheduleTick();
    },
    [cancelRaf, scheduleTick],
  );

  const reset = useCallback(() => {
    cancelRaf();
    targetCodePointsRef.current = [];
    renderedCountRef.current = 0;
    finishCallbackRef.current = null;
    finishTriggeredRef.current = false;
    setDisplayedText("");
    setIsAnimating(false);
  }, [cancelRaf]);

  const finishWithFinalText = useCallback(
    (finalText: string, onComplete: () => void) => {
      if (!finalText) {
        reset();
        onComplete();
        return;
      }

      const finalPoints = Array.from(finalText);
      const bufferedStr = targetCodePointsRef.current.join("");

      if (bufferedStr === "" || finalText.startsWith(bufferedStr)) {
        targetCodePointsRef.current = finalPoints;
      } else {
        let commonPrefix = 0;
        const limit = Math.min(targetCodePointsRef.current.length, finalPoints.length);
        while (
          commonPrefix < limit &&
          targetCodePointsRef.current[commonPrefix] === finalPoints[commonPrefix]
        ) {
          commonPrefix += 1;
        }
        targetCodePointsRef.current = finalPoints;
        if (renderedCountRef.current > commonPrefix) {
          renderedCountRef.current = commonPrefix;
          setDisplayedText(finalPoints.slice(0, commonPrefix).join(""));
        }
      }

      if (
        prefersReducedMotion() ||
        renderedCountRef.current >= targetCodePointsRef.current.length
      ) {
        cancelRaf();
        renderedCountRef.current = targetCodePointsRef.current.length;
        setDisplayedText(finalText);
        setIsAnimating(false);
        finishCallbackRef.current = null;
        finishTriggeredRef.current = true;
        onComplete();
        return;
      }

      finishCallbackRef.current = onComplete;
      finishTriggeredRef.current = false;
      scheduleTick();
    },
    [cancelRaf, reset, scheduleTick],
  );

  useEffect(() => {
    return () => {
      cancelRaf();
    };
  }, [cancelRaf]);

  return {
    displayedText,
    isAnimating,
    enqueueDelta,
    finishWithFinalText,
    reset,
  };
}
