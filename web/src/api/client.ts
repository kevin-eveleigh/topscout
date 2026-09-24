// The typed API client, generated from the API's OpenAPI spec (`npm run api-types` after
// `uv run topscout openapi --out web/openapi.json`). Same origin, cookie session.
import createClient from "openapi-fetch";

import type { components, paths } from "./schema";

export type Schemas = components["schemas"];
export type Week = Schemas["Week"];
export type Me = Schemas["Me"];
export type Ruleset = Schemas["Ruleset"];
export type PlayerLine = Schemas["PlayerLine"];
export type MarketPlayer = Schemas["MarketPlayer"];
export type SettingsOut = Schemas["SettingsOut"];
export type SyncOut = Schemas["SyncOut"];

export const api = createClient<paths>({ baseUrl: "", credentials: "same-origin" });

export class ApiError extends Error {
  status: number;
  code?: string;
  constructor(status: number, message: string, code?: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

/** The data of an openapi-fetch result, or an ApiError with the server's own words. */
export function unwrap<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.error !== undefined || result.data === undefined) {
    const detail = (result.error as { detail?: unknown } | undefined)?.detail;
    if (detail && typeof detail === "object" && "message" in detail) {
      const d = detail as { message: string; code?: string };
      throw new ApiError(result.response.status, d.message, d.code);
    }
    const message =
      typeof detail === "string"
        ? detail
        : result.response.status === 401
          ? "Niet ingelogd."
          : "Er ging iets mis. Probeer het opnieuw.";
    throw new ApiError(result.response.status, message);
  }
  return result.data;
}
