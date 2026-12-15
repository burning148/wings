import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type ActorRole = components["schemas"]["ActorRole"];
export type RiskLevel = components["schemas"]["RiskLevel"];
export type EntityType = "Ticket" | "ComplianceReview";

export interface ApiResult<T> {
  ok: boolean;
  status: number;
  data: T | null;
  errorDetail: string | null;
}

export const apiClient = createClient<paths>({
  baseUrl: "",
  credentials: "include",
});

export function extractErrorDetail(error: unknown, status: number): string {
  if (error && typeof error === "object" && "detail" in error) {
    const detail = (error as { detail?: unknown }).detail;
    if (typeof detail === "string") {
      return detail;
    }
    if (detail && typeof detail === "object" && "message" in detail) {
      const msg = (detail as { message?: unknown }).message;
      if (typeof msg === "string") {
        return msg;
      }
    }
    try {
      return JSON.stringify(detail);
    } catch {
      return `HTTP ${status}`;
    }
  }
  return `HTTP ${status}`;
}
