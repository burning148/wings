import { extractErrorDetail, type ApiResult } from "./client";
import type { WorkThreadDetail } from "./workspace";

export interface CopilotDiffItem {
  original: string;
  rewritten: string;
  reason: string;
}

export interface CopilotDraftPayload {
  title: string;
  verdict: "pass" | "pass_with_edits" | "block";
  verdict_label: string;
  risk_level: "low" | "medium" | "high";
  diffs: CopilotDiffItem[];
  rewritten_text: string;
  guardrail_note: string;
}

export interface CopilotMessageResponse {
  thread: WorkThreadDetail;
  copilot_draft?: CopilotDraftPayload | null;
}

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
