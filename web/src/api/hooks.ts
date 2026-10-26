import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import type { Schemas } from "./client";
import { api, unwrap } from "./client";

export const useMe = () =>
  useQuery({ queryKey: ["me"], queryFn: async () => unwrap(await api.GET("/api/me")) });

export const useWeek = (poll = false) =>
  useQuery({
    queryKey: ["week"],
    queryFn: async () => unwrap(await api.GET("/api/week")),
    refetchInterval: poll ? 5_000 : 60_000,
  });

export const useRuleset = () =>
  useQuery({
    queryKey: ["ruleset"],
    queryFn: async () => unwrap(await api.GET("/api/ruleset")),
    staleTime: 3_600_000,
  });

export const useSettings = () =>
  useQuery({ queryKey: ["settings"], queryFn: async () => unwrap(await api.GET("/api/settings")) });

export function useSync() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (vars: { payload: Record<string, unknown>; via: "bookmarklet" | "paste" }) =>
      unwrap(await api.POST("/api/sync", { body: vars })),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["week"] });
      qc.invalidateQueries({ queryKey: ["me"] });
    },
  });
}

export function useLogout() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      await api.POST("/api/auth/logout");
    },
    onSuccess: () => qc.clear(),
  });
}

export function useLinkTelegram() {
  return useMutation({
    mutationFn: async () => unwrap(await api.POST("/api/settings/telegram")),
    onSuccess: (link) => {
      window.location.href = link.url;
    },
  });
}

/** Email reminders on or off, keeping the other preferences as they are. */
export function useEmailReminders() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (email: boolean) => {
      const current = unwrap(await api.GET("/api/settings"));
      return unwrap(await api.PUT("/api/settings/prefs", { body: { ...current.prefs, email } }));
    },
    onSuccess: (data) => {
      qc.setQueryData(["settings"], data);
      qc.invalidateQueries({ queryKey: ["me"] });
    },
  });
}

// What you fielded (docs/web.md, "Jouw opstelling"): one round's entry, and every round.
export const useLineup = (round: number | null) =>
  useQuery({
    queryKey: ["lineup", round],
    enabled: round !== null,
    queryFn: async () =>
      unwrap(await api.GET("/api/rounds/{number}/lineup", { params: { path: { number: round! } } })),
  });

export const useRounds = () =>
  useQuery({ queryKey: ["rounds"], queryFn: async () => unwrap(await api.GET("/api/rounds")) });

function useLineupChange<V>(fn: (vars: V) => Promise<unknown>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      for (const key of ["week", "rounds", "lineup"]) qc.invalidateQueries({ queryKey: [key] });
    },
  });
}

export const useSaveLineup = () =>
  useLineupChange(async (v: { round: number; body: Schemas["LineupIn"] }) =>
    unwrap(await api.PUT("/api/rounds/{number}/lineup", { params: { path: { number: v.round } }, body: v.body })),
  );

export const useAdviceUsed = () =>
  useLineupChange(async (round: number) =>
    unwrap(await api.POST("/api/rounds/{number}/lineup/advice", { params: { path: { number: round } } })),
  );

export const useClearLineup = () =>
  useLineupChange(async (round: number) => {
    const res = await api.DELETE("/api/rounds/{number}/lineup", { params: { path: { number: round } } });
    if (!res.response.ok) throw new Error("Wissen lukte niet. Probeer het opnieuw.");
  });
