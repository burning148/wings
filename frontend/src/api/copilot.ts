import { extractErrorDetail, notifyAuthErrorIfNeeded, type ApiResult } from "./client";
import type { components } from "./schema";

export type CopilotDiffItem = components["schemas"]["CopilotDiffItem"];
export type CopilotDraftPayload = components["schemas"]["CopilotDraftPayload"];
export type CopilotMessageResponse = components["schemas"]["CopilotMessageResponse"];

export async function sendCopilotMessage(
  threadId: string,
  content: string,
): Promise<ApiResult<CopilotMessageResponse>> {
  const response = await fetch(
    `/api/v1/workspace/copilot/${encodeURIComponent(threadId)}/messages`,
    {
      method: "POST",
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ content }),
    },
  );

  let parsed: unknown = null;
  try {
    parsed = await response.json();
  } catch {
    parsed = null;
  }

  if (!response.ok || !parsed || typeof parsed !== "object") {
    notifyAuthErrorIfNeeded(
      `/api/v1/workspace/copilot/${encodeURIComponent(threadId)}/messages`,
      response.status,
      parsed,
    );
    return {
      ok: false,
      status: response.status,
      data: null,
      errorDetail: extractErrorDetail(parsed, response.status),
    };
  }

  return {
    ok: true,
    status: response.status,
    data: parsed as CopilotMessageResponse,
    errorDetail: null,
  };
}
