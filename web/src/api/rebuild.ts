// The weekly rebuild (slice 8, docs/designs/weekly-draft.md): the free round's best 18 on
// Deze week, its choices, the "Stap voor stap" checklist, "Alles overnemen" and Eruit / Erin. Every write
// carries the revision it saw; a stale one (another device) reloads with a message (R11).
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import type { Schemas, Week } from "./client";
import { api, ApiError, unwrap } from "./client";

export type Rebuild = Schemas["Rebuild"];
export type RebuildShirt = Schemas["RebuildShirt"];
export type RebuildChange = Schemas["RebuildChange"];
export type RebuildPlayer = Schemas["RebuildPlayer"];
export type RebuildCost = Schemas["RebuildCost"];
export type RebuildCandidate = Schemas["RebuildCandidate"];
export type RebuildSwapOption = Schemas["RebuildSwapOption"];
export type Choice = "lock" | "free" | "block";

export const STALE_MESSAGE = "Bijgewerkt op een ander apparaat.";

/** The rebuild on its own (the checklist page); Deze week reads it from /api/week. */
export const useRebuild = () =>
  useQuery({ queryKey: ["rebuild"], queryFn: async () => unwrap(await api.GET("/api/rebuild")) });

/** A write: the answer replaces the rebuild in both caches; a stale write reloads both and
 * says why. */
function useRebuildWrite<V>(fn: (vars: V) => Promise<Rebuild>) {
  const qc = useQueryClient();
  const [stale, setStale] = useState(false);
  const mutation = useMutation({
    mutationFn: fn,
    onMutate: () => setStale(false),
    onSuccess: (rebuild) => {
      qc.setQueryData(["rebuild"], rebuild);
      qc.setQueryData<Week>(["week"], (week) => (week ? { ...week, rebuild } : week));
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409 && error.code === "stale") {
        setStale(true);
        qc.invalidateQueries({ queryKey: ["week"] });
        qc.invalidateQueries({ queryKey: ["rebuild"] });
      }
    },
  });
  return { ...mutation, stale };
}

export const useChoice = () =>
  useRebuildWrite(async (v: { player_id: number; choice: Choice; revision: number }) =>
    unwrap(await api.POST("/api/rebuild/choice", { body: v })),
  );

export const useHandPick = () =>
  useRebuildWrite(async (v: { tapped: number; pick: number; revision: number }) =>
    unwrap(await api.POST("/api/rebuild/pick", { body: v })),
  );

export const useTick = () =>
  useRebuildWrite(async (v: { out: number | null; in: number; done: boolean; revision: number }) =>
    unwrap(await api.POST("/api/rebuild/tick", { body: v })),
  );

export const useStep = () =>
  useRebuildWrite(async (v: { name: "lineup" | "captain" | "prediction"; done: boolean; revision: number }) =>
    unwrap(await api.POST("/api/rebuild/step", { body: v })),
  );

/** "Alles overnemen" / "Gebruiken": the whole week changes (the squad, the advice). */
export function useAdopt() {
  const qc = useQueryClient();
  const [stale, setStale] = useState(false);
  const mutation = useMutation({
    mutationFn: async (v: { revision: number; squad: number[] }) =>
      unwrap(await api.POST("/api/rebuild/adopt", { body: v })),
    onMutate: () => setStale(false),
    onSuccess: (week) => {
      qc.setQueryData(["week"], week);
      if (week.rebuild) qc.setQueryData(["rebuild"], week.rebuild);
      qc.invalidateQueries({ queryKey: ["me"] });
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) {
        if (error.code === "stale") setStale(true);
        qc.invalidateQueries({ queryKey: ["week"] });
        qc.invalidateQueries({ queryKey: ["rebuild"] });
      }
    },
  });
  return { ...mutation, stale };
}

/** Je 18 wijzigen (W26): who can come in for this player (Erin). */
export const useSwapOptions = (out: number | null, revision: number) =>
  useQuery({
    queryKey: ["rebuild-swap", out, revision],
    enabled: out !== null,
    queryFn: async () => unwrap(await api.GET("/api/rebuild/swap", { params: { query: { out: out! } } })),
  });

/** Eruit / Erin saved: the squad changes, so the whole week does (like adopting). */
export function useSwap() {
  const qc = useQueryClient();
  const [stale, setStale] = useState(false);
  const mutation = useMutation({
    mutationFn: async (v: { out: number; in: number; revision: number }) =>
      unwrap(await api.POST("/api/rebuild/swap", { body: v })),
    onMutate: () => setStale(false),
    onSuccess: (week) => {
      qc.setQueryData(["week"], week);
      if (week.rebuild) qc.setQueryData(["rebuild"], week.rebuild);
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) {
        if (error.code === "stale") setStale(true);
        qc.invalidateQueries({ queryKey: ["week"] });
        qc.invalidateQueries({ queryKey: ["rebuild"] });
      }
    },
  });
  return { ...mutation, stale };
}

/** What Altijd and Nooit kiezen cost for one player: computed on tap (R8). The revision
 * keys it, so a changed choice asks again. */
export const useCost = (player: number | null, revision: number) =>
  useQuery({
    queryKey: ["rebuild-cost", player, revision],
    enabled: player !== null,
    staleTime: Infinity,
    queryFn: async () =>
      unwrap(await api.GET("/api/rebuild/cost", { params: { query: { player: player! } } })),
  });

/** "Zelf een ander kiezen": five replacements with their exact cost. */
export const useCandidates = (player: number | null, revision: number, open: boolean) =>
  useQuery({
    queryKey: ["rebuild-candidates", player, revision],
    enabled: player !== null && open,
    staleTime: Infinity,
    queryFn: async () =>
      unwrap(await api.GET("/api/rebuild/candidates", { params: { query: { player: player! } } })),
  });

/** "€ 49,6 mln", "−€ 0,4 mln" */
export function mln(amount: number): string {
  const v = Math.abs(amount) / 1_000_000;
  const text = v.toLocaleString("nl-NL", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  return `${amount < 0 ? "−" : ""}€ ${text} mln`;
}

/** "+12", "−3", "±0" */
export function signed(v: number): string {
  return `${v > 0 ? "+" : v < 0 ? "−" : "±"}${Math.abs(v)}`;
}

export function points(n: number): string {
  return `${n} ${n === 1 ? "punt" : "punten"}`;
}
