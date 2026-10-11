import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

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
