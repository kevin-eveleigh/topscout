import { useEffect, useState } from "react";

/** Seconds since the component mounted, a few times a second. */
export function useElapsed(): number {
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    const start = Date.now();
    const tick = setInterval(() => setElapsed((Date.now() - start) / 1000), 250);
    return () => clearInterval(tick);
  }, []);
  return elapsed;
}

/** A bar for a wait we can't measure (owner, 2026-11-23: so nobody thinks it hangs and
 * leaves). It eases toward the end, ~68% at `expected` seconds, and never claims to be
 * done; a sheen keeps moving over it, off under reduced motion. */
export function WaitBar({ elapsed, expected, label }: { elapsed: number; expected: number; label: string }) {
  const done = 0.95 * (1 - Math.exp(-elapsed / (0.8 * expected)));
  return (
    <div className="wait-bar" role="progressbar" aria-label={label} aria-busy="true">
      <i style={{ width: `${Math.max(4, 100 * done)}%` }} />
    </div>
  );
}
