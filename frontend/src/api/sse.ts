import { extractErrorDetail } from "./client";

export interface SseEventEnvelope {
  type?: string;
  text?: string;
  message?: string;
  [key: string]: unknown;
}

export interface ConsumeSseOptions {
  url: string;
  method: "GET" | "POST";
  body?: unknown;
  signal?: AbortSignal;
  onUnauthorized?: () => void;
  onEvent: (event: SseEventEnvelope) => void;
  onError?: (message: string) => void;
}

export async function consumeSseStream(options: ConsumeSseOptions): Promise<boolean> {
  const headers: Record<string, string> = {
    Accept: "text/event-stream",
  };
  let serializedBody: string | undefined;
  if (options.method === "POST") {
    headers["Content-Type"] = "application/json";
    serializedBody = JSON.stringify(options.body ?? {});
  }

  let response: Response;
  try {
    response = await fetch(options.url, {
      method: options.method,
      credentials: "include",
      headers,
      body: serializedBody,
      signal: options.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      return false;
    }
    options.onError?.("网络连接中断，请稍后重试");
    return false;
  }

  if (response.status === 401) {
    options.onUnauthorized?.();
    return false;
  }

  if (!response.ok || !response.body) {
    let parsed: unknown = null;
    try {
      parsed = await response.json();
    } catch {
      parsed = null;
    }
    options.onError?.(extractErrorDetail(parsed, response.status));
    return false;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const dispatchFrame = (frameText: string) => {
    const lines = frameText.split(/\r?\n/);
    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line || line.startsWith(":") || !line.startsWith("data:")) {
        continue;
      }
      const jsonText = line.slice(5).trim();
      if (!jsonText) {
        continue;
      }
      try {
        const evt = JSON.parse(jsonText) as SseEventEnvelope;
        options.onEvent(evt);
      } catch {
        // Ignore incomplete SSE fragment
      }
    }
  };

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = frames.pop() ?? "";
      for (const frame of frames) {
        dispatchFrame(frame);
      }
    }

    if (buffer.trim()) {
      dispatchFrame(buffer);
    }
    return true;
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      return false;
    }
    options.onError?.("流式连接中断，请稍后重试");
    return false;
  }
}
