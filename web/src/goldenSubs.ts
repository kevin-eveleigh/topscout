// The golden-sub calculator's state lives in the URL (docs/web.md), so a reload or the
// back button keeps the plan: ?uit=12,34&in=56&terug=12:14,78:niet
// ("terug in ronde 14"; "niet": out to the end of the half).

export type PlanState = {
  outs: number[];
  ins: number[];
  returns: Record<number, number | null>;
};

function ids(value: string | null): number[] {
  return (value ?? "")
    .split(",")
    .map((s) => Number(s))
    .filter((n) => Number.isInteger(n) && n > 0);
}

export function parsePlan(params: URLSearchParams): PlanState {
  const returns: Record<number, number | null> = {};
  for (const part of (params.get("terug") ?? "").split(",")) {
    const [pid, back] = part.split(":");
    const id = Number(pid);
    if (!Number.isInteger(id) || id <= 0 || back === undefined) continue;
    if (back === "niet") returns[id] = null;
    else if (Number.isInteger(Number(back)) && Number(back) > 0) returns[id] = Number(back);
  }
  return { outs: [...new Set(ids(params.get("uit")))], ins: [...new Set(ids(params.get("in")))], returns };
}

export function planQuery(state: PlanState): URLSearchParams {
  const params = new URLSearchParams();
  if (state.outs.length) params.set("uit", state.outs.join(","));
  if (state.ins.length) params.set("in", state.ins.join(","));
  const terug = Object.entries(state.returns).map(([pid, back]) => `${pid}:${back ?? "niet"}`);
  if (terug.length) params.set("terug", terug.join(","));
  return params;
}

/** The link that opens the calculator with a plan filled in. */
export function planLink(outs: number[], ins: number[]): string {
  const q = planQuery({ outs, ins, returns: {} }).toString();
  return `/gouden-wissels${q ? `?${q}` : ""}`;
}

/** Taking a player out also drops the ins that only his place made room for. */
export function withoutOut(state: PlanState, out: number, position: (id: number) => string): PlanState {
  const outs = state.outs.filter((p) => p !== out);
  const room: Record<string, number> = {};
  for (const p of outs) room[position(p)] = (room[position(p)] ?? 0) + 1;
  const ins = state.ins.filter((p) => {
    const pos = position(p);
    if (!room[pos]) return false;
    room[pos] -= 1;
    return true;
  });
  return { ...state, outs, ins };
}

const ONE: Record<string, string> = { GK: "keeper", DEF: "verdediger", MID: "middenvelder", FWD: "aanvaller" };
const MANY: Record<string, string> = { GK: "keepers", DEF: "verdedigers", MID: "middenvelders", FWD: "aanvallers" };

/** "een aanvaller", "2 verdedigers" */
export function places(open: Record<string, number>): string {
  return Object.entries(open)
    .filter(([, n]) => n > 0)
    .map(([pos, n]) => (n === 1 ? `een ${ONE[pos]}` : `${n} ${MANY[pos]}`))
    .join(" en ");
}

export function positionOne(pos: string): string {
  return ONE[pos] ?? pos;
}
