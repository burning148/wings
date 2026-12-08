import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

export type HealthzResponse = components["schemas"]["HealthzResponse"];
export type ReadyzResponse = components["schemas"]["ReadyzResponse"];
export type ReadinessCheckResult = components["schemas"]["ReadinessCheckResult"];
export type SystemInfoResponse = components["schemas"]["SystemInfoResponse"];

export const apiClient = createClient<paths>({
  baseUrl: "",
});

export async function fetchHealthz(): Promise<HealthzResponse> {
  const { data, error } = await apiClient.GET("/healthz");
  if (error || !data) {
    throw new Error("Failed to fetch /healthz");
  }
  return data;
}

export async function fetchReadyz(): Promise<{
  httpStatus: number;
  payload: ReadyzResponse;
}> {
  const { data, error, response } = await apiClient.GET("/readyz");
  const payload = data ?? (error as ReadyzResponse | undefined);
  if (!payload) {
    throw new Error(`Failed to fetch /readyz (HTTP ${response.status})`);
  }
  return { httpStatus: response.status, payload };
}

export async function fetchSystemInfo(
  demoAccessToken?: string,
): Promise<{ httpStatus: number; payload: SystemInfoResponse | null }> {
  const headers: Record<string, string> = {};
  if (demoAccessToken && demoAccessToken.trim().length > 0) {
    headers.Authorization = `Bearer ${demoAccessToken.trim()}`;
  }
  const { data, response } = await apiClient.GET("/api/v1/system/info", {
    headers,
  });
  return { httpStatus: response.status, payload: data ?? null };
}
