import { expect, test, type Page } from "@playwright/test";
import type { components } from "../src/api/schema";

type WorkThreadDetail = components["schemas"]["WorkThreadDetail"];

const threadId = "WT-BROWSER-RUN";
const root = "/api/v1/workspace";
const date = "2026-12-28T08:00:00Z";
const thread: WorkThreadDetail = {
  id: threadId,
  category: "Copilot",
  entity_type: null,
  entity_id: null,
  assigned_role: "Operator",
  owner_staff_id: "STAFF-RUN-TEST",
  title: "运行时序测试",
  subtitle: "",
  status: "chatting",
  risk_level: "neutral",
  risk_label: "",
  created_at: date,
  updated_at: date,
  updated_at_label: "刚刚",
  title_locked: false,
  is_pinned: false,
  is_archived: false,
  uncovered_scope_warning: false,
  is_running: false,
  run_status: "idle",
  messages: [],
  evidence_summary: "",
  evidence_items: [],
  draft: null,
  copilot_draft: null,
  sent_messages: [],
  sent_summary: null,
  read_only_reason: null,
};

interface Wire {
  requests: { method: string; cursor: string | null; path: string }[];
  emit: (index: number, cursor: string, event: object) => void;
  close: (index: number) => void;
}

type RunTestWindow = typeof globalThis & {
  runWire: Wire;
  sessionStorage: { getItem: (key: string) => string | null };
};

async function workspace(page: Page, options: { lazy?: boolean } = {}) {
  let detail = thread;
  let stopCount = 0;
  let releaseStop: (() => void) | undefined;
  const waitForStopResponse = new Promise<void>((resolve) => { releaseStop = resolve; });
  await page.route("**/api/v1/auth/me", (route) => route.fulfill({
    json: {
      id: "STAFF-RUN-TEST",
      display_name: "运营专员",
      role: "Operator",
      roles: ["Operator"],
      permissions: ["workspace:use"],
      must_change_password: false,
    },
  }));
  await page.route(`**${root}/threads?*`, (route) => route.fulfill({
    json: { pending: [], pinned: [], recent: options.lazy ? [] : [detail], has_more: false },
  }));
  await page.route(`**${root}/threads/${threadId}`, (route) => route.fulfill({ json: detail }));
  await page.route(`**${root}/threads/${threadId}/run/stop`, async (route) => {
    stopCount += 1;
    if (options.lazy) await waitForStopResponse;
    detail = { ...thread, subtitle: "已停止生成" };
    return route.fulfill({ json: detail });
  });
  await page.addInitScript(() => {
    const browser = globalThis as RunTestWindow;
    const fetchOriginal = browser.fetch.bind(browser);
    const encoder = new TextEncoder();
    const streams: ReadableStreamDefaultController<Uint8Array>[] = [];
    browser.runWire = {
      requests: [],
      emit: (index, cursor, event) => streams[index].enqueue(
        encoder.encode(`id: ${cursor}\ndata: ${JSON.stringify(event)}\n\n`),
      ),
      close: (index) => streams[index].close(),
    };
    browser.fetch = (input, init) => {
      const request = new Request(input, init);
      const path = new URL(request.url).pathname;
      if (path.startsWith("/api/v1/workspace/") &&
          (path.endsWith("/messages/stream") || path.endsWith("/run/stream"))) {
        browser.runWire.requests.push({
          method: request.method, cursor: request.headers.get("Last-Event-ID"), path,
        });
        // 由用例控制帧及 EOF，允许模拟断开订阅后仍迟到的帧。
        const stream = new ReadableStream<Uint8Array>({
          start: (controller) => { streams.push(controller); },
        });
        return Promise.resolve(new Response(stream, { headers: { "Content-Type": "text/event-stream" } }));
      }
      return fetchOriginal(input, init);
    };
  });
  await page.goto(options.lazy ? "/" : `/threads/${threadId}`);
  await expect(page.getByTestId("workspace-composer-input")).toBeEnabled();
  return {
    running: () => { detail = { ...thread, is_running: true, run_status: "running" }; },
    stopCount: () => stopCount,
    releaseStop: () => releaseStop?.(),
    requests: () => page.evaluate(() => (globalThis as RunTestWindow).runWire.requests),
    emit: (index: number, cursor: string, event: object) =>
      page.evaluate(({ index, cursor, event }) => (globalThis as RunTestWindow).runWire.emit(index, cursor, event), { index, cursor, event }),
    close: (index: number) => page.evaluate((index) => (globalThis as RunTestWindow).runWire.close(index), index),
    send: async (text: string) => {
      await page.getByTestId("workspace-composer-input").fill(text);
      await page.getByTestId("workspace-composer-input").press("Enter");
    },
  };
}

test("旧运行的迟到事件不会覆盖同一工作会话的新运行", async ({ page }) => {
  const wire = await workspace(page);
  await wire.send("第一轮问题");
  await expect.poll(wire.requests).toHaveLength(1);
  await wire.emit(0, "old:1", { type: "delta", text: "旧运行进度" });
  await wire.emit(0, "old:2", { type: "done", thread });
  await expect(page.getByTestId("workspace-composer-input")).toBeEnabled();

  await wire.send("第二轮问题");
  await expect.poll(wire.requests).toHaveLength(2);
  await wire.emit(1, "new:1", { type: "delta", text: "新运行正文" });
  await wire.emit(0, "old:3", { type: "delta", text: "旧连接迟到正文" });
  await wire.emit(0, "old:4", { type: "done", thread });
  await wire.emit(1, "old:5", { type: "done", thread });
  await wire.emit(1, "new:2", { type: "delta", text: "继续生成" });
  await expect(page.getByTestId("streaming-ai-message").locator("p")).toHaveText("新运行正文继续生成");
  await expect(page.getByTestId("workspace-composer-stop")).toBeVisible();
});

test("分帧应用后刷新，游标和正文一起恢复且不重复", async ({ page }) => {
  const wire = await workspace(page);
  await wire.send("需要续流的问题");
  await expect.poll(wire.requests).toHaveLength(1);
  wire.running();
  await wire.emit(0, "current:1", { type: "delta", text: "第一段。" });
  await expect(page.getByTestId("streaming-ai-message").locator("p")).toHaveText("第一段。");

  await page.reload();
  await expect.poll(wire.requests).toEqual([{
    method: "GET", cursor: "current:1", path: `${root}/threads/${threadId}/run/stream`,
  }]);
  await wire.emit(0, "current:1", { type: "delta", text: "第一段。" });
  await wire.emit(0, "current:2", { type: "delta", text: "第二段。" });
  await expect(page.getByTestId("streaming-ai-message").locator("p")).toHaveText("第一段。第二段。");
  await wire.emit(0, "current:3", { type: "progress", step_id: "check", text: "正在核验" });
  await expect.poll(() => page.evaluate(() => {
    const stored = (globalThis as RunTestWindow).sessionStorage.getItem("wings_active_run_snapshots_v2");
    return stored ? JSON.parse(stored).runs["WT-BROWSER-RUN"].cursor : null;
  })).toBe("current:3");

  await page.reload();
  await expect.poll(async () => (await wire.requests())[0]?.cursor).toBe("current:3");
  await wire.emit(0, "replacement:1", { type: "delta", text: "新运行从头回放。" });
  await expect(page.getByTestId("streaming-ai-message").locator("p")).toHaveText("新运行从头回放。");
});

test("首帧前点击停止，取得会话 ID 后只请求一次停止", async ({ page }) => {
  const wire = await workspace(page, { lazy: true });
  await wire.send("新工作会话的第一条消息");
  await expect.poll(wire.requests).toHaveLength(1);
  await page.getByTestId("workspace-composer-stop").click();
  await expect(page.getByTestId("workspace-composer-stop")).toBeDisabled();
  expect(wire.stopCount()).toBe(0);
  await expect(page.getByText("已停止生成", { exact: true })).toHaveCount(0);

  await wire.emit(0, "lazy:1", { type: "thread_created", thread_id: threadId, title: thread.title });
  await expect.poll(wire.stopCount).toBe(1);
  await expect(page).toHaveURL(new RegExp(`/threads/${threadId}$`));
  await wire.emit(0, "lazy:2", { type: "done", thread, finish_reason: "stopped" });
  await expect(page.getByTestId("workspace-composer-input")).toBeDisabled();
  wire.releaseStop();
  await expect(page.getByTestId("workspace-composer-input")).toBeEnabled();
  expect(await wire.requests()).toHaveLength(1);
  expect(wire.stopCount()).toBe(1);
});

test("自动重连耗尽后手动接回原运行，不重发用户消息", async ({ page }) => {
  const wire = await workspace(page);
  await wire.send("发送一次的问题");
  await expect.poll(wire.requests).toHaveLength(1);
  wire.running();
  await wire.emit(0, "current:1", { type: "delta", text: "已保存的进度。" });
  await expect(page.getByTestId("streaming-ai-message").locator("p")).toHaveText("已保存的进度。");
  await wire.close(0);
  for (let i = 1; i <= 3; i++) {
    await expect.poll(wire.requests).toHaveLength(i + 1);
    await wire.close(i);
  }
  await expect(page.getByText("连接已断开，已保留当前进度")).toBeVisible();
  await expect(page.getByTestId("streaming-ai-message").locator("p")).toHaveText("已保存的进度。");
  await page.getByRole("button", { name: "重连", exact: true }).click();
  await expect.poll(wire.requests).toHaveLength(5);
  const requests = await wire.requests();
  expect(requests.filter((request) => request.method === "POST")).toHaveLength(1);
  expect(requests.slice(1).map((request) => request.cursor)).toEqual(Array(4).fill("current:1"));
  await wire.emit(4, "current:2", { type: "delta", text: "接回运行。" });
  await expect(page.getByTestId("streaming-ai-message").locator("p")).toHaveText("已保存的进度。接回运行。");
});
