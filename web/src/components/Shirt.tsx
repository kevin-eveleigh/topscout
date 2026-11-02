import { useId } from "react";

type Kit = { body: string; accent: string; pattern: "solid" | "stripes" | "halves" | "band" };

// Approximate home kits of the 2026-27 Eredivisie, by Scorito's club short name. A club
// that isn't listed (a newly promoted one) gets a neutral shirt.
const KITS: Record<string, Kit> = {
  ADO: { body: "#00873e", accent: "#ffd100", pattern: "halves" },
  AJA: { body: "#ffffff", accent: "#d2122e", pattern: "band" },
  AZ: { body: "#e30613", accent: "#ffffff", pattern: "solid" },
  CAM: { body: "#ffd200", accent: "#0050a0", pattern: "solid" },
  EXC: { body: "#1a1a1a", accent: "#e30613", pattern: "stripes" },
  FEY: { body: "#e30613", accent: "#ffffff", pattern: "halves" },
  FOR: { body: "#ffd200", accent: "#00843d", pattern: "solid" },
  GAE: { body: "#e30613", accent: "#ffd200", pattern: "halves" },
  GRO: { body: "#00a651", accent: "#ffffff", pattern: "halves" },
  HEE: { body: "#1b4b9c", accent: "#ffffff", pattern: "stripes" },
  NEC: { body: "#e30613", accent: "#00843d", pattern: "stripes" },
  PEC: { body: "#0058a3", accent: "#ffffff", pattern: "stripes" },
  PSV: { body: "#e30613", accent: "#ffffff", pattern: "stripes" },
  SPA: { body: "#e30613", accent: "#ffffff", pattern: "stripes" },
  TEL: { body: "#ffffff", accent: "#e30613", pattern: "solid" },
  TWE: { body: "#e30613", accent: "#ffffff", pattern: "solid" },
  UTR: { body: "#e30613", accent: "#ffffff", pattern: "solid" },
  WIL: { body: "#d7141a", accent: "#ffffff", pattern: "stripes" },
};
const NEUTRAL: Kit = { body: "#e8ece6", accent: "#5d665b", pattern: "solid" };

const SHAPE =
  "M16 6 L24 3 Q32 9 40 3 L48 6 L60 16 L53 27 L47 23 L47 58 Q32 61 17 58 L17 23 L11 27 L4 16 Z";

/** A shirt in the club's colours. */
export function Shirt({ club, size = 44 }: { club: string | null | undefined; size?: number }) {
  const kit = (club && KITS[club]) || NEUTRAL;
  const id = useId().replace(/:/g, "");
  return (
    <svg width={size} height={size} viewBox="0 0 64 64" aria-hidden="true" className="shirt">
      <defs>
        <clipPath id={`c${id}`}>
          <path d={SHAPE} />
        </clipPath>
      </defs>
      <g clipPath={`url(#c${id})`}>
        <rect width="64" height="64" fill={kit.body} />
        {kit.pattern === "stripes" &&
          [20, 32, 44].map((x) => <rect key={x} x={x - 3} y="0" width="6" height="64" fill={kit.accent} />)}
        {kit.pattern === "halves" && <rect x="32" y="0" width="32" height="64" fill={kit.accent} />}
        {kit.pattern === "band" && <rect x="24" y="0" width="16" height="64" fill={kit.accent} />}
        {kit.pattern === "solid" && (
          <>
            <path d="M4 16 L11 27 L17 23 L17 18 Z" fill={kit.accent} opacity="0.9" />
            <path d="M60 16 L53 27 L47 23 L47 18 Z" fill={kit.accent} opacity="0.9" />
          </>
        )}
        <path d="M24 3 Q32 9 40 3 L40 5 Q32 12 24 5 Z" fill={kit.accent} />
      </g>
      <path d={SHAPE} fill="none" stroke="rgba(0,0,0,.35)" strokeWidth="1.2" />
    </svg>
  );
}

/** A place in the squad still to fill: a dashed shirt with a plus, for the green pitch. */
export function EmptyShirt({ size = 40 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 64 64" aria-hidden="true" className="shirt">
      <path d={SHAPE} fill="rgba(255,255,255,.10)" stroke="rgba(255,255,255,.75)" strokeWidth="2" strokeDasharray="4 3" />
      <path d="M32 24 V44 M22 34 H42" stroke="#fff" strokeWidth="3.5" strokeLinecap="round" />
    </svg>
  );
}
