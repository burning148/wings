import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

const OPERATOR_ACCOUNT = "lin.xiao@wings-hr.cn";
const OPERATOR_PASSWORD = "wings-staff-123";
const PEER_OPERATOR_ACCOUNT = "chen.mo@wings-hr.cn";
const PEER_OPERATOR_PASSWORD = "wings-risk-123";

const LEGACY_AND_DEMO_TESTIDS = [
  "role-switcher",
  "role-btn-CaseSpecialist",
  "role-btn-ComplianceReviewer",
  "demo-tools-trigger",
  "reset-sandbox-btn",
  "open-simulator-btn",
  "event-simulator-modal",
  "workbench-topbar",
  "budget-banner",
  "prompt-version-badge",
  "prompt-provenance-modal",
  "regression-export-modal",
  "bulk-export-jsonl-btn",
  "tab-approvals",
  "tab-all-cases",
  "tab-versions",
] as const;

const FORBIDDEN_TECH_SNIPPETS = [
  "doubao",
  "gemini",
  "input_tokens",
  "output_tokens",
  "ttft_ms",
  "latency_ms",
  "prompt_version",
  "git_sha",
  "step_spans",
  '"source_type"',
  '"verified_facts"',
] as const;

interface SeededTicketIds {
  triageTicketId: string;
  pendingTicketId: string;
  complianceReviewId: string;
}

async function assertZeroDemoChrome(page: Page): Promise<void> {
  for (const testId of LEGACY_AND_DEMO_TESTIDS) {
    await expect(page.getByTestId(testId)).toHaveCount(0);
  }
  const bodyText = (await page.locator("body").textContent()) ?? "";
  expect(bodyText).not.toContain("重置沙盒");
  expect(bodyText).not.toContain("Demo Sandbox");
  expect(bodyText).not.toContain("Prompt 溯源");
  expect(bodyText).not.toContain("导出回归");
}

async function loginAsStaff(page: Page, account: string, password: string): Promise<void> {
  await page.goto("/");
  await expect(page.getByTestId("staff-login-page")).toBeVisible();
  await assertZeroDemoChrome(page);
  await page.getByTestId("staff-account-input").fill(account);
  await page.getByTestId("staff-password-input").fill(password);
  await page.getByTestId("staff-login-submit").click();
  await expect(page.getByTestId("workspace-sidebar")).toBeVisible();
  await expect(page.getByTestId("workspace-canvas")).toBeVisible();
}

async function seedWorkspaceTickets(request: APIRequestContext): Promise<SeededTicketIds> {
  const resetResp = await request.post("/api/v1/sandbox/reset");
  expect(resetResp.ok()).toBeTruthy();

  const suffix = Date.now().toString(36);

  const triageResp = await request.post("/api/v1/events/ticket-messages", {
    data: {
      event_id: `e2e-triage-${suffix}`,
      worker_code: "WK-SZ-001",
      site_code: "SZ-BAOAN-01",
      content: "4月12日宝安分拣夜班我明明干满8小时了，系统怎么显示下班缺卡、核定工时0小时？",
      occurred_at: "2026-04-15T10:05:00Z",
      execution: "sync",
    },
  });
  expect(triageResp.status()).toBe(200);
  const triageBody = (await triageResp.json()) as {
    ticket_id: string;
    assigned_role: string;
    status: string;
  };
  expect(triageBody.status).toBe("pending_approval");
  expect(triageBody.assigned_role).toBe("Operator");

  const pendingResp = await request.post("/api/v1/events/ticket-messages", {
    data: {
      event_id: `e2e-pending-${suffix}`,
      worker_code: "WK-SH-004",
      site_code: "SH-PUDONG-02",
      content: "4月12日迟到扣款金额不对，请核查处理。",
      occurred_at: "2026-04-15T10:06:00Z",
      execution: "sync",
    },
  });
  expect(pendingResp.status()).toBe(200);
  const pendingBody = (await pendingResp.json()) as {
    ticket_id: string;
    assigned_role: string;
    status: string;
  };
  expect(pendingBody.status).toBe("pending_approval");
  expect(pendingBody.assigned_role).toBe("Operator");

  const crResp = await request.post("/api/v1/events/compliance-reviews", {
    data: {
      event_id: `e2e-cr-${suffix}`,
      client_code: "Client-SZ",
      site_code: "SZ-BAOAN-01",
      review_type: "settlement_batch",
      settlement_batch_code: "BATCH-SZ-202604-02",
      occurred_at: "2026-04-15T10:07:00Z",
      execution: "sync",
    },
  });
  expect(crResp.status()).toBe(200);
  const crBody = (await crResp.json()) as { review_id: string };

  return {
    triageTicketId: triageBody.ticket_id,
    pendingTicketId: pendingBody.ticket_id,
    complianceReviewId: crBody.review_id,
  };
}

test.describe.serial("Wings AI-Native Workspace E2E Acceptance", () => {
  let seeded: SeededTicketIds;

  test.beforeAll(async ({ request }) => {
    seeded = await seedWorkspaceTickets(request);
  });

  test("1. Pure Staff Login, Variant A Layout, and Zero Demo Chrome", async ({ page }) => {
    await page.goto("/");

    const loginPage = page.getByTestId("staff-login-page");
    await expect(loginPage).toBeVisible();
    await assertZeroDemoChrome(page);
    await expect(loginPage.locator("select")).toHaveCount(0);

    await page.getByTestId("staff-account-input").fill(OPERATOR_ACCOUNT);
    await page.getByTestId("staff-password-input").fill(OPERATOR_PASSWORD);
    await page.getByTestId("staff-login-submit").click();

    await expect(page.getByTestId("workspace-sidebar")).toBeVisible();
    await expect(page.getByTestId("workspace-canvas")).toBeVisible();
    await assertZeroDemoChrome(page);

    await expect(page.getByTestId("new-chat-btn")).toContainText("新对话");
    await expect(page.getByTestId("thread-search-input")).toBeVisible();
    await expect(page.getByTestId("pending-section-heading")).toContainText("待你确认");
    await expect(page.getByTestId("recent-section-heading")).toContainText("近期记录");

    await expect(page.getByTestId("staff-display-name")).toHaveText("林晓");
    await expect(page.getByTestId("staff-role-title")).toHaveText("运营专员");
    await expect(page.getByTestId("logout-btn")).toBeVisible();

    await expect(page.getByTestId(`thread-row-tkt-${seeded.triageTicketId}`)).toBeVisible();
    await expect(page.getByTestId(`thread-row-tkt-${seeded.pendingTicketId}`)).toBeVisible();
  });

  test("2. Pending Triage: Evidence Collapse, Inline Edit, Chat Rewrite, Single-CTA Confirm", async ({
    page,
  }) => {
    await loginAsStaff(page, OPERATOR_ACCOUNT, OPERATOR_PASSWORD);

    const pendingGroup = page.locator(".ws-side-group", {
      has: page.getByTestId("pending-section-heading"),
    });
    const recentGroup = page.locator(".ws-side-group", {
      has: page.getByTestId("recent-section-heading"),
    });

    const threadRowTestId = `thread-row-tkt-${seeded.triageTicketId}`;
    await pendingGroup.getByTestId(threadRowTestId).click();

    await expect(page.getByTestId("workspace-draft-card")).toBeVisible();

    // 证据折叠摘要渲染 -> 点击展开清晰业务卡片（零技术字段泄露）
    const toggleBtn = page.getByTestId("evidence-toggle-btn");
    await expect(toggleBtn).toBeVisible();
    await expect(toggleBtn).toHaveAttribute("aria-expanded", "false");
    await toggleBtn.click();
    await expect(toggleBtn).toHaveAttribute("aria-expanded", "true");

    const drawer = page.getByTestId("evidence-drawer");
    await expect(drawer).toBeVisible();
    await expect(drawer).toContainText(/班次记录|结算明细|合规规则/);

    const canvasText = (await page.getByTestId("workspace-canvas").textContent()) ?? "";
    for (const leakedToken of FORBIDDEN_TECH_SNIPPETS) {
      expect(canvasText).not.toContain(leakedToken);
    }

    // 内联编辑草稿文本框 -> 指示标签更新为“已微调”
    const draftTextarea = page.getByTestId("draft-textarea");
    const initialDraft = await draftTextarea.inputValue();
    expect(initialDraft.length).toBeGreaterThan(10);
    await draftTextarea.fill(`${initialDraft}（专员补充：请留意个人中心通知）`);
    await expect(page.getByTestId("draft-edit-indicator")).toContainText("已微调");

    // 通过底部输入框发送自然语言改写指令 -> 改写草稿且不自动发送
    const composer = page.getByTestId("workspace-composer-input");
    await composer.fill("语气柔和一些，加上明天前处理");
    await page.getByTestId("workspace-composer-send").click();

    await expect(page.getByTestId("workspace-canvas")).toContainText(/脱敏|护栏/);
    await expect(draftTextarea).toHaveValue(/明天/);
    await expect(page.getByTestId("sent-summary-card")).toHaveCount(0);
    await expect(pendingGroup.getByTestId(threadRowTestId)).toBeVisible();

    // 单一主确认按钮 -> 办结工作会话并将其从“待你确认”移至“近期记录”
    await page.getByTestId("draft-confirm-btn").click();
    await expect(page.getByTestId("sent-summary-card")).toBeVisible();
    await expect(page.getByTestId("workspace-canvas")).toContainText("已确认");
    await expect(page.getByTestId("draft-confirm-btn")).toHaveCount(0);

    await expect(pendingGroup.getByTestId(threadRowTestId)).toHaveCount(0);
    await expect(recentGroup.getByTestId(threadRowTestId)).toBeVisible();
  });

  test("3. 运营专员在同一待办收件箱优先审批高风险合规预审单", async ({ page }) => {
    await loginAsStaff(page, OPERATOR_ACCOUNT, OPERATOR_PASSWORD);
    const pendingGroup = page.locator(".ws-side-group", {
      has: page.getByTestId("pending-section-heading"),
    });
    const ticketRow = pendingGroup.getByTestId(`thread-row-tkt-${seeded.pendingTicketId}`);
    const reviewRow = pendingGroup.getByTestId(`thread-row-cr-${seeded.complianceReviewId}`);
    await expect(ticketRow).toBeVisible();
    await expect(reviewRow).toBeVisible();
    await expect(pendingGroup.locator('[data-testid^="thread-row-"]').first()).toHaveAttribute(
      "data-testid",
      `thread-row-cr-${seeded.complianceReviewId}`,
    );

    await reviewRow.click();
    await expect(page.getByTestId("workspace-canvas")).toContainText("高危复核");
    await expect(page.getByTestId("draft-confirm-btn")).toBeEnabled();
    await expect(page.getByRole("button", { name: /升级|转交风控/ })).toHaveCount(0);
    await page.getByTestId("draft-confirm-btn").click();
    await expect(page.getByTestId("sent-summary-card")).toBeVisible();
    await expect(reviewRow).toHaveCount(0);
    await expect(ticketRow).toBeVisible();
  });

  test("4. Free Copilot (+ 新对话): Worker Fact Lookup and Ad-Hoc Compliance Pre-Review", async ({
    page,
  }) => {
    await loginAsStaff(page, OPERATOR_ACCOUNT, OPERATOR_PASSWORD);

    // 点击 + 新对话 -> 展示空状态与 3 条快捷引导提示词
    await page.getByTestId("new-chat-btn").click();
    await expect(page.getByTestId("copilot-empty-state")).toBeVisible();
    await expect(page.getByTestId("copilot-starter-0")).toBeVisible();
    await expect(page.getByTestId("copilot-starter-1")).toBeVisible();
    await expect(page.getByTestId("copilot-starter-2")).toBeVisible();

    // 跨实体只读查询零工考勤与扣款明细
    await page
      .getByTestId("workspace-composer-input")
      .fill("查一下顾长安近 7 天在浦东门店的考勤和扣款明细");
    await page.getByTestId("workspace-composer-send").click();

    const factCard = page.locator(".ws-fact-card").first();
    await expect(factCard).toBeVisible();
    await expect(factCard).toContainText(/顾\*\*|WK-SH-003/);

    const copilotEvidenceBtn = page.getByTestId("evidence-toggle-btn");
    await expect(copilotEvidenceBtn).toBeVisible();
    await copilotEvidenceBtn.click();
    await expect(page.getByTestId("evidence-drawer")).toBeVisible();

    // 在新的 Copilot 对话中进行即席合规预审 -> 渲染改写对比卡片与复制按钮
    await page.getByTestId("new-chat-btn").click();
    await expect(page.getByTestId("copilot-empty-state")).toBeVisible();
    await page
      .getByTestId("workspace-composer-input")
      .fill("帮我审一下这段招聘启事：限35岁以下男性，入职押3天工资，日薪220元");
    await page.getByTestId("workspace-composer-send").click();

    const copilotDraftCard = page.getByTestId("copilot-draft-card");
    await expect(copilotDraftCard).toBeVisible();
    await expect(copilotDraftCard.locator(".ws-diff-item").first()).toBeVisible();

    const rewrittenArea = page.getByTestId("copilot-draft-textarea");
    await expect(rewrittenArea).toBeVisible();
    const rewrittenText = await rewrittenArea.inputValue();
    expect(rewrittenText).not.toContain("限35岁以下男性");

    const copyBtn = page.getByTestId("copy-copilot-draft-btn");
    await expect(copyBtn).toContainText("复制合规文案");
    await copyBtn.click();
    await expect(copyBtn).toContainText("已复制合规文案");

    // 刷新浏览器 -> 持久化的 copilot_draft 恢复合规改写卡片与差异对比
    await page.reload();
    const recentGroup = page.locator(".ws-side-group", {
      has: page.getByTestId("recent-section-heading"),
    });
    await recentGroup.locator('[data-testid^="thread-row-WT-"]').first().click();
    await expect(page.getByTestId("copilot-draft-card")).toBeVisible();
    await expect(page.getByTestId("copilot-draft-card").locator(".ws-diff-item").first()).toBeVisible();
    await expect(page.getByTestId("copilot-draft-textarea")).toHaveValue(rewrittenText);
  });

  test("5. Lazy New Chat, /threads/<id> URL Deep-Link, Reload, History Navigation, and Invalid Fallback", async ({
    page,
  }) => {
    const emptyCreateRequests: string[] = [];
    page.on("request", (req) => {
      if (
        req.method() === "POST" &&
        new URL(req.url()).pathname === "/api/v1/workspace/threads"
      ) {
        emptyCreateRequests.push(req.url());
      }
    });

    await loginAsStaff(page, OPERATOR_ACCOUNT, OPERATOR_PASSWORD);

    const wtRows = page.locator('[data-testid^="thread-row-WT-"]');
    await expect(page.getByTestId(`thread-row-tkt-${seeded.triageTicketId}`)).toBeVisible();
    const initialWtCount = await wtRows.count();

    // 重复点击「新对话」不落库空会话，始终停留在 / 空白画布
    await page.getByTestId("new-chat-btn").click();
    await page.getByTestId("new-chat-btn").click();
    await expect(page).toHaveURL(/\/$/);
    await expect(page.getByTestId("copilot-empty-state")).toBeVisible();
    await expect(page.getByTestId("copilot-starter-0")).toBeVisible();
    await expect(page.getByTestId("workspace-composer-input")).toBeEnabled();
    expect(emptyCreateRequests).toHaveLength(0);
    await expect(wtRows).toHaveCount(initialWtCount);

    // 发出首条消息 -> 原子建会话并同步 /threads/WT-... URL
    await page
      .getByTestId("workspace-composer-input")
      .fill("帮我核查这段文案：限35岁以下男性，入职押2天工资");
    await page.getByTestId("workspace-composer-send").click();

    await expect(page).toHaveURL(/\/threads\/WT-[a-zA-Z0-9-]+$/);
    const createdThreadUrl = page.url();
    const createdThreadId = new URL(createdThreadUrl).pathname.replace(/^\/threads\//, "");

    await expect(page.getByTestId("copilot-draft-card")).toBeVisible();
    await expect(page.getByTestId(`thread-row-${createdThreadId}`)).toBeVisible();
    await expect(wtRows).toHaveCount(initialWtCount + 1);
    expect(emptyCreateRequests).toHaveLength(0);

    // 刷新页面 -> 保持在当前会话详情
    await page.reload();
    await expect(page).toHaveURL(createdThreadUrl);
    await expect(page.getByTestId("copilot-draft-card")).toBeVisible();
    await expect(page.getByTestId("thread-detail-title")).toBeVisible();

    // 切换已有会话并验证浏览器前进/后退
    await page.getByTestId(`thread-row-tkt-${seeded.triageTicketId}`).click();
    await expect(page).toHaveURL(new RegExp(`/threads/tkt-${seeded.triageTicketId}$`));
    await expect(page.getByTestId("thread-detail-title")).toBeVisible();

    await page.goBack();
    await expect(page).toHaveURL(createdThreadUrl);
    await expect(page.getByTestId("copilot-draft-card")).toBeVisible();

    await page.goForward();
    await expect(page).toHaveURL(new RegExp(`/threads/tkt-${seeded.triageTicketId}$`));

    // 点击「新对话」回到 /，再后退回工单会话
    await page.getByTestId("new-chat-btn").click();
    await expect(page).toHaveURL(/\/$/);
    await expect(page.getByTestId("copilot-empty-state")).toBeVisible();

    await page.goBack();
    await expect(page).toHaveURL(new RegExp(`/threads/tkt-${seeded.triageTicketId}$`));

    // 直接打开不存在的深链 -> 友好提示并平滑回落到 /
    await page.goto("/threads/WT-does-not-exist-9999");
    await expect(page.getByTestId("workspace-toast")).toContainText(/不存在|已返回工作空间/);
    await expect(page).toHaveURL(/\/$/);
    await expect(page.getByTestId("copilot-empty-state")).toBeVisible();

    // 切换为其他员工账号访问私有 Copilot 深链 -> 无权提示并平滑回落到 /
    await page.getByTestId("logout-btn").click();
    await expect(page.getByTestId("staff-login-page")).toBeVisible();
    await page.getByTestId("staff-account-input").fill(PEER_OPERATOR_ACCOUNT);
    await page.getByTestId("staff-password-input").fill(PEER_OPERATOR_PASSWORD);
    await page.getByTestId("staff-login-submit").click();
    await expect(page.getByTestId("workspace-sidebar")).toBeVisible();

    await page.goto(createdThreadUrl);
    await expect(page.getByTestId("workspace-toast")).toContainText("无权访问");
    await expect(page).toHaveURL(/\/$/);
    await expect(page.getByTestId("copilot-empty-state")).toBeVisible();
  });

  test("6. Unified ThreadViewState: Rename, Pin, Archive Confirm, Soft Delete Undo, and Account Isolation", async ({
    page,
  }) => {
    await loginAsStaff(page, PEER_OPERATOR_ACCOUNT, PEER_OPERATOR_PASSWORD);

    const targetThreadId = `tkt-${seeded.pendingTicketId}`;
    const row = page.getByTestId(`thread-row-${targetThreadId}`);
    await expect(row).toBeVisible();
    await row.click();
    await expect(page.getByTestId("thread-detail-title")).toBeVisible();
    const originalTitle = ((await page.getByTestId("thread-detail-title").textContent()) ?? "").trim();

    // 1. 悬停打开 ... 菜单 -> 重命名，侧栏与画布标题实时同步
    await row.hover();
    await page.getByTestId(`thread-menu-trigger-${targetThreadId}`).click();
    await expect(page.getByTestId(`thread-menu-${targetThreadId}`)).toBeVisible();
    await page.getByTestId(`thread-action-rename-${targetThreadId}`).click();
    const renameInput = page.getByTestId(`thread-rename-input-${targetThreadId}`);
    await expect(renameInput).toBeVisible();
    await renameInput.fill("风控重点复核工单");
    await renameInput.press("Enter");

    await expect(page.getByTestId(`thread-row-${targetThreadId}`)).toContainText("风控重点复核工单");
    await expect(page.getByTestId("thread-detail-title")).toHaveText("风控重点复核工单");

    // 2. 置顶 -> 进入「已置顶」区
    await page.getByTestId(`thread-row-${targetThreadId}`).hover();
    await page.getByTestId(`thread-menu-trigger-${targetThreadId}`).click();
    await page.getByTestId(`thread-action-pin-${targetThreadId}`).click();
    const pinnedGroup = page.locator(".ws-side-group", {
      has: page.getByTestId("pinned-section-heading"),
    });
    await expect(pinnedGroup.getByTestId(`thread-row-${targetThreadId}`)).toBeVisible();

    // 3. 对 pending 会话点击归档 -> 弹出二次确认框 -> 确认后进入「已归档」视图并可恢复
    await pinnedGroup.getByTestId(`thread-row-${targetThreadId}`).hover();
    await page.getByTestId(`thread-menu-trigger-${targetThreadId}`).click();
    await page.getByTestId(`thread-action-archive-${targetThreadId}`).click();
    await expect(page.getByTestId("thread-action-confirm-modal")).toBeVisible();
    await page.getByTestId("thread-action-confirm-submit").click();
    await expect(page.getByTestId(`thread-row-${targetThreadId}`)).toHaveCount(0);

    await page.getByTestId("sidebar-view-archived-btn").click();
    await expect(page.getByTestId("archived-section-heading")).toBeVisible();
    await expect(page.getByTestId(`thread-row-${targetThreadId}`)).toBeVisible();

    await page.getByTestId(`thread-row-${targetThreadId}`).hover();
    await page.getByTestId(`thread-menu-trigger-${targetThreadId}`).click();
    await page.getByTestId(`thread-action-archive-${targetThreadId}`).click();
    await page.getByTestId("sidebar-view-active-btn").click();
    await expect(pinnedGroup.getByTestId(`thread-row-${targetThreadId}`)).toBeVisible();

    // 4. 对 pending 会话点击删除 -> 弹出二次确认框 -> 确认后立即隐藏并弹出 5 秒撤销 Toast -> 点击撤销立即恢复
    await pinnedGroup.getByTestId(`thread-row-${targetThreadId}`).hover();
    await page.getByTestId(`thread-menu-trigger-${targetThreadId}`).click();
    await page.getByTestId(`thread-action-delete-${targetThreadId}`).click();
    await expect(page.getByTestId("thread-action-confirm-modal")).toBeVisible();
    await page.getByTestId("thread-action-confirm-submit").click();
    await expect(page.getByTestId(`thread-row-${targetThreadId}`)).toHaveCount(0);

    const undoBtn = page.getByTestId("workspace-toast-undo-btn");
    await expect(undoBtn).toBeVisible();
    await expect(undoBtn).toContainText("撤销");
    await undoBtn.click();
    await expect(pinnedGroup.getByTestId(`thread-row-${targetThreadId}`)).toBeVisible();

    // 5. 账号隔离校验：林晓仍看到原始标题，不受陈默重命名与置顶影响
    await page.getByTestId("logout-btn").click();
    await expect(page.getByTestId("staff-login-page")).toBeVisible();
    await page.getByTestId("staff-account-input").fill(OPERATOR_ACCOUNT);
    await page.getByTestId("staff-password-input").fill(OPERATOR_PASSWORD);
    await page.getByTestId("staff-login-submit").click();

    await expect(page.getByTestId("pinned-section-heading")).toHaveCount(0);
    const specialistRow = page.getByTestId(`thread-row-${targetThreadId}`);
    await expect(specialistRow).toBeVisible();
    await expect(specialistRow).toContainText(originalTitle);
    await expect(specialistRow).not.toContainText("风控重点复核工单");
  });

  test("7. Time Grouping, Empty Pending Auto-Hide, Desktop Collapse, and Ctrl+K Full-Text Search Modal", async ({
    page,
  }) => {
    await loginAsStaff(page, OPERATOR_ACCOUNT, OPERATOR_PASSWORD);

    // 1. 近期记录区块内部包含时间子分组（且保持外层 .ws-side-group 兼容既有选择器）
    const recentGroup = page.locator(".ws-side-group", {
      has: page.getByTestId("recent-section-heading"),
    });
    await expect(recentGroup).toBeVisible();
    await expect(recentGroup.locator(".ws-side-subgroup").first()).toBeVisible();
    await expect(
      recentGroup.locator(".ws-side-subgroup .ws-side-subheading").first(),
    ).toContainText(/^(今天|昨天|近 7 天|更早)$/);

    // 2. 桌面端侧栏折叠/展开，释放画布空间并保留入口
    const sidebar = page.getByTestId("workspace-sidebar");
    const expandedBox = await sidebar.boundingBox();
    expect(expandedBox).not.toBeNull();
    await page.getByTestId("sidebar-toggle-btn").click();
    await expect(sidebar).toHaveAttribute("data-collapsed", "true");
    await expect(page.getByTestId("new-chat-btn")).toBeVisible();
    await expect(page.getByTestId("sidebar-search-modal-btn")).toBeVisible();
    await expect
      .poll(async () => (await sidebar.boundingBox())?.width ?? Infinity)
      .toBeLessThan(expandedBox!.width);

    await page.getByTestId("sidebar-toggle-btn").click();
    await expect(sidebar).toHaveAttribute("data-collapsed", "false");

    // 3. 在空待办场景下自动隐藏「待你确认」整组（不展示空占位）
    const pendingListResp = await page.request.get("/api/v1/workspace/threads");
    expect(pendingListResp.ok()).toBeTruthy();
    const pendingListJson = (await pendingListResp.json()) as {
      pending: Array<{ id: string }>;
    };
    const archivedForTest: string[] = [];
    for (const item of pendingListJson.pending) {
      const archResp = await page.request.patch(
        `/api/v1/workspace/threads/${encodeURIComponent(item.id)}/view-state`,
        { data: { archived: true } },
      );
      expect(archResp.ok()).toBeTruthy();
      archivedForTest.push(item.id);
    }

    try {
      await page.reload();
      await expect(page.getByTestId("recent-section-heading")).toBeVisible();
      await expect(page.getByTestId("pending-section-heading")).toHaveCount(0);
      await expect(page.getByTestId("workspace-sidebar")).not.toContainText("当前没有待拍板的事项");
    } finally {
      for (const tid of archivedForTest) {
        await page.request.patch(
          `/api/v1/workspace/threads/${encodeURIComponent(tid)}/view-state`,
          { data: { archived: false } },
        );
      }
    }

    // 4. Ctrl+K 快捷搜索弹窗：检索历史消息正文，展示命中片段，键盘回车直达目标会话
    await page.reload();
    await expect(page.getByTestId("workspace-sidebar")).toBeVisible();
    await page.keyboard.press("Control+k");
    const searchModal = page.getByTestId("thread-search-modal");
    await expect(searchModal).toBeVisible();
    const modalInput = page.getByTestId("thread-search-modal-input");
    await expect(modalInput).toBeFocused();

    // 关键词来自 Test 2 工单原始消息正文（非标题）
    const keyword = "下班缺卡";
    await modalInput.fill(keyword);
    const targetResult = page.getByTestId(`search-result-tkt-${seeded.triageTicketId}`);
    await expect(targetResult).toBeVisible();
    await expect(
      page.getByTestId(`search-result-snippet-tkt-${seeded.triageTicketId}`),
    ).toContainText(keyword);

    // 键盘方向键选择并回车直达
    await modalInput.press("ArrowDown");
    await modalInput.press("ArrowUp");
    await modalInput.press("Enter");
    await expect(searchModal).toHaveCount(0);
    await expect(page).toHaveURL(new RegExp(`/threads/tkt-${seeded.triageTicketId}$`));
    await expect(page.getByTestId("thread-detail-title")).toBeVisible();

    // ESC 关闭弹窗
    await page.keyboard.press("Control+k");
    await expect(searchModal).toBeVisible();
    await modalInput.press("Escape");
    await expect(searchModal).toHaveCount(0);
  });

  // 工单 #41：新对话首轮发送后，后台 FAST 档异步提炼标题并无需刷新平滑更新侧栏与画布标题
  test("8. First-Turn Auto Title Refinement Smoothly Updates Sidebar and Header Without Reload", async ({
    page,
  }) => {
    await loginAsStaff(page, OPERATOR_ACCOUNT, OPERATOR_PASSWORD);

    await page.getByTestId("new-chat-btn").click();
    await expect(page.getByTestId("copilot-empty-state")).toBeVisible();

    await page
      .getByTestId("workspace-composer-input")
      .fill("帮我审一下这段招聘启事：限35岁以下男性，入职押3天工资，日薪220元");
    await page.getByTestId("workspace-composer-send").click();

    await expect(page).toHaveURL(/\/threads\/WT-[a-zA-Z0-9-]+$/);
    const createdThreadId = new URL(page.url()).pathname.replace(/^\/threads\//, "");

    // 不手动刷新页面，等待后台提炼标题平滑同步至画布标题栏与侧栏条目
    await expect(page.getByTestId("copilot-draft-card")).toBeVisible();
    await expect(page.getByTestId("thread-detail-title")).toHaveText("招聘启事合规风险预审");
    await expect(page.getByTestId(`thread-row-${createdThreadId}`)).toContainText(
      "招聘启事合规风险预审",
    );
  });

  // 工单 #39：AI 执行轨迹持久化至后端，刷新浏览器后仍以默认折叠摘要回看且可展开查看人话步骤
  test("9. Persisted Agent Process Trace Survives Reload Collapsed and Expands Without Tech Leaks", async ({
    page,
  }) => {
    await loginAsStaff(page, OPERATOR_ACCOUNT, OPERATOR_PASSWORD);

    await page.getByTestId("new-chat-btn").click();
    await expect(page.getByTestId("copilot-empty-state")).toBeVisible();

    await page
      .getByTestId("workspace-composer-input")
      .fill("帮我审一下这段招聘启事：限35岁以下男性，入职押3天工资，日薪220元");
    await page.getByTestId("workspace-composer-send").click();

    await expect(page).toHaveURL(/\/threads\/WT-[a-zA-Z0-9-]+$/);
    const createdUrl = page.url();
    await expect(page.getByTestId("copilot-draft-card")).toBeVisible();

    // 刷新页面后通过持久化 trace 字段恢复默认折叠态的执行轨迹摘要
    await page.reload();
    await expect(page).toHaveURL(createdUrl);
    await expect(page.getByTestId("thread-detail-title")).toBeVisible();

    const traceWrap = page.getByTestId("agent-process-trace").first();
    await expect(traceWrap).toBeVisible();
    await expect(traceWrap).toHaveAttribute("data-finish-reason", "completed");

    const toggleBtn = traceWrap.locator("button.ws-trace-pill");
    await expect(toggleBtn).toHaveAttribute("aria-expanded", "false");
    await expect(toggleBtn).toContainText(/已完成 \d+ 步核查/);

    // 点击展开查看完整人话步骤
    await toggleBtn.click();
    await expect(toggleBtn).toHaveAttribute("aria-expanded", "true");
    const timeline = traceWrap.locator(".ws-trace-timeline");
    await expect(timeline).toBeVisible();
    await expect(timeline.locator(".ws-trace-step").first()).toBeVisible();
    await expect(timeline).toContainText(/已明确查证目标|已完成合规预审分析|合规规则/);

    // 校验画布与展开轨迹零内部技术字段泄漏
    const canvasText = ((await page.getByTestId("workspace-canvas").textContent()) ?? "").toLowerCase();
    for (const forbidden of FORBIDDEN_TECH_SNIPPETS) {
      expect(canvasText).not.toContain(forbidden.toLowerCase());
    }
  });

  // 工单 #40：多会话后台运行态微动效、切走不中止且切回自动重连续看、显式点击停止保留半截回复
  test("10. Background Run Indicator, Switch-Away Without Stop, Reconnect Replay, and Explicit Stop Persistence", async ({
    page,
  }) => {
    await loginAsStaff(page, OPERATOR_ACCOUNT, OPERATOR_PASSWORD);

    // 创建一个真实 Copilot 会话用于验证切走后台运行与重连续看
    const createAResp = await page.request.post("/api/v1/workspace/threads", {
      data: { title: "后台并行测试会话" },
    });
    expect(createAResp.status()).toBe(201);
    const threadA = (await createAResp.json()) as {
      id: string;
      category: string;
      status: string;
      risk_level: string;
      risk_label: string;
      created_at: string;
      updated_at: string;
      updated_at_label: string;
      title: string;
      subtitle: string;
    };

    const stopCallsForA: string[] = [];
    let streamAReconnected = false;

    await page.route(`**/api/v1/workspace/threads/${threadA.id}/run/stop`, async (route) => {
      stopCallsForA.push(route.request().url());
      await route.continue();
    });

    // 通过轻量 fetch 模拟保持打开的 SSE，避免 Playwright fulfill 提前 buffered 结束
    await page.addInitScript(
      ({ targetId }) => {
        const win = globalThis as unknown as {
          fetch: typeof fetch;
          location: { origin: string };
          sessionStorage: { getItem: (key: string) => string | null };
        };
        const origFetch = win.fetch.bind(win);
        const enc = new TextEncoder();
        const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
        const storeKey = "__wings_e2e_stopped_thread__";

        win.fetch = async (input, init) => {
          const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
          const method = (
            init?.method ?? (typeof Request !== "undefined" && input instanceof Request ? input.method : "GET")
          ).toUpperCase();
          const pathname = new URL(url, win.location.origin).pathname;

          // 会话 A 初始流式发送：先发步骤和前半段 delta，然后保持悬挂等待切走
          if (method === "POST" && pathname === `/api/v1/workspace/copilot/${targetId}/messages/stream`) {
            const stream = new ReadableStream({
              async start(ctrl) {
                ctrl.enqueue(
                  enc.encode(
                    `data: ${JSON.stringify({
                      type: "progress",
                      text: "正在核对零工考勤明细…",
                      step_id: "bg-1",
                      status: "running",
                      kind: "tool",
                    })}\n\n`,
                  ),
                );
                ctrl.enqueue(
                  enc.encode(
                    `data: ${JSON.stringify({
                      type: "delta",
                      text: "前半段核查内容已生成，",
                    })}\n\n`,
                  ),
                );
                await sleep(15000);
                try {
                  ctrl.close();
                } catch {
                  // 已被切换中止
                }
              },
            });
            return new Response(stream, {
              status: 200,
              headers: { "Content-Type": "text/event-stream" },
            });
          }

          // 会话 A 切回重连：先回放步骤与前半段，再续推后半段与 done
          if (method === "GET" && pathname === `/api/v1/workspace/threads/${targetId}/run/stream`) {
            const nowIso = new Date().toISOString();
            const stream = new ReadableStream({
              async start(ctrl) {
                ctrl.enqueue(
                  enc.encode(
                    `data: ${JSON.stringify({
                      type: "progress",
                      text: "正在核对零工考勤明细…",
                      step_id: "bg-1",
                      status: "done",
                      kind: "tool",
                    })}\n\n`,
                  ),
                );
                ctrl.enqueue(
                  enc.encode(
                    `data: ${JSON.stringify({
                      type: "delta",
                      text: "前半段核查内容已生成，",
                    })}\n\n`,
                  ),
                );
                await sleep(150);
                ctrl.enqueue(
                  enc.encode(
                    `data: ${JSON.stringify({
                      type: "delta",
                      text: "后半段核查结论已补充完成。",
                    })}\n\n`,
                  ),
                );
                ctrl.enqueue(
                  enc.encode(
                    `data: ${JSON.stringify({
                      type: "done",
                      thread: {
                        id: targetId,
                        category: "Copilot",
                        entity_type: null,
                        entity_id: null,
                        owner_staff_id: "STAFF-CS-001",
                        assigned_role: "Operator",
                        title: "后台并行测试会话",
                        subtitle: "已完成核查",
                        status: "chatting",
                        risk_level: "neutral",
                        risk_label: "自由对话",
                        created_at: nowIso,
                        updated_at: nowIso,
                        updated_at_label: "刚刚",
                        is_running: false,
                        messages: [
                          {
                            id: "e2e-u-1",
                            sender: "user",
                            sender_name: "林晓",
                            timestamp: "刚刚",
                            text: "查一下后台并行核查任务",
                            created_at: nowIso,
                          },
                          {
                            id: "e2e-a-1",
                            sender: "ai",
                            sender_name: "Wings 助手",
                            timestamp: "刚刚",
                            text: "前半段核查内容已生成，后半段核查结论已补充完成。",
                            trace: {
                              steps: [
                                {
                                  id: "bg-1",
                                  label: "已核对零工考勤明细",
                                  status: "done",
                                  kind: "tool",
                                },
                              ],
                              duration_seconds: 1.2,
                              finish_reason: "completed",
                            },
                            created_at: nowIso,
                          },
                        ],
                      },
                    })}\n\n`,
                  ),
                );
                ctrl.close();
              },
            });
            return new Response(stream, {
              status: 200,
              headers: { "Content-Type": "text/event-stream" },
            });
          }

          const rawStopped = win.sessionStorage.getItem(storeKey);
          if (rawStopped && method === "GET" && pathname === `/api/v1/workspace/threads/${targetId}`) {
            const parsed = JSON.parse(rawStopped) as { is_running?: boolean };
            return new Response(JSON.stringify(parsed), {
              status: 200,
              headers: { "Content-Type": "application/json" },
            });
          }

          return origFetch(input, init);
        };
      },
      { targetId: threadA.id },
    );

    // 刷新以激活上面的 fetch 拦截
    await page.reload();
    await expect(page.getByTestId(`thread-row-${threadA.id}`)).toBeVisible();
    await page.getByTestId(`thread-row-${threadA.id}`).click();
    await expect(page).toHaveURL(new RegExp(`/threads/${threadA.id}$`));
    await expect(page.getByTestId(`thread-row-${threadA.id}`)).toHaveClass(/is-active/);
    await expect(page.getByTestId("workspace-composer-input")).toBeVisible();

    // 发起流式提问，等待运行态与停止按钮出现
    await page.getByTestId("workspace-composer-input").fill("查一下后台并行核查任务");
    await page.getByTestId("workspace-composer-send").click();
    await expect(page.getByTestId("workspace-composer-stop")).toBeVisible();
    await expect(page.getByTestId("streaming-ai-message")).toContainText("前半段核查内容已生成");

    // 切走到其他工单会话 -> 不调用 stop，侧栏原会话保持运行态脉冲微动效
    await page.getByTestId(`thread-row-tkt-${seeded.triageTicketId}`).click();
    await expect(page).toHaveURL(new RegExp(`/threads/tkt-${seeded.triageTicketId}$`));
    await expect(page.getByTestId("thread-detail-title")).toBeVisible();
    expect(stopCallsForA).toHaveLength(0);
    await expect(page.getByTestId(`thread-running-indicator-${threadA.id}`)).toBeVisible();

    // 切回运行中会话（模拟服务端返回 is_running: true）-> 自动重连续看并完成
    await page.route(`**/api/v1/workspace/threads/${threadA.id}`, async (route) => {
      if (route.request().method() === "GET") {
        streamAReconnected = true;
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            ...threadA,
            owner_staff_id: "STAFF-CS-001",
            assigned_role: "Operator",
            is_running: true,
            messages: [
              {
                id: "e2e-u-1",
                sender: "user",
                sender_name: "林晓",
                timestamp: "刚刚",
                text: "查一下后台并行核查任务",
                created_at: threadA.created_at,
              },
            ],
            evidence_summary: "",
            evidence_items: [],
            draft: null,
            copilot_draft: null,
            sent_messages: [],
            sent_summary: null,
            read_only_reason: null,
          }),
        });
        return;
      }
      await route.continue();
    });
    await page.getByTestId(`thread-row-${threadA.id}`).click();
    await expect.poll(() => streamAReconnected).toBe(true);
    await expect(page.getByTestId("workspace-canvas")).toContainText("后半段核查结论已补充完成");
    await expect(page.getByTestId(`thread-running-indicator-${threadA.id}`)).toHaveCount(0);
    await page.unroute(`**/api/v1/workspace/threads/${threadA.id}`);

    // 显式点击「停止生成」：调用 POST /run/stop 并持久化半截回复与「已停止生成」标注（刷新保留）
    const stoppedDetail = {
      ...threadA,
      owner_staff_id: "STAFF-CS-001",
      assigned_role: "Operator",
      is_running: false,
      messages: [
        {
          id: "e2e-u-stop",
          sender: "user",
          sender_name: "林晓",
          timestamp: "刚刚",
          text: "查一下后台并行核查任务",
          created_at: threadA.created_at,
        },
        {
          id: "e2e-a-stop",
          sender: "ai",
          sender_name: "Wings 助手",
          timestamp: "刚刚",
          text: "前半段核查内容已生成，",
          trace: {
            steps: [
              {
                id: "bg-1",
                label: "正在核对零工考勤明细…",
                status: "running",
                kind: "tool",
              },
            ],
            duration_seconds: 0.8,
            finish_reason: "stopped",
          },
          created_at: threadA.updated_at,
        },
      ],
      evidence_summary: "",
      evidence_items: [],
      draft: null,
      copilot_draft: null,
      sent_messages: [],
      sent_summary: null,
      read_only_reason: null,
    };

    await page.unroute(`**/api/v1/workspace/threads/${threadA.id}/run/stop`);
    await page.route(`**/api/v1/workspace/threads/${threadA.id}/run/stop`, async (route) => {
      stopCallsForA.push(route.request().url());
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(stoppedDetail),
      });
    });

    await page.getByTestId("workspace-composer-input").fill("再次发起测试显式停止");
    await page.getByTestId("workspace-composer-send").click();
    await expect(page.getByTestId("workspace-composer-stop")).toBeVisible();
    await expect(page.getByTestId("streaming-ai-message")).toContainText("前半段核查内容已生成");

    await page.evaluate(
      ({ detail }) => {
        const win = globalThis as unknown as {
          sessionStorage: { setItem: (key: string, value: string) => void };
        };
        win.sessionStorage.setItem("__wings_e2e_stopped_thread__", JSON.stringify(detail));
      },
      { detail: stoppedDetail },
    );

    await page.getByTestId("workspace-composer-stop").click();
    await expect.poll(() => stopCallsForA.length).toBe(1);
    await expect(page.getByTestId("workspace-toast")).toContainText("已停止生成");

    const stoppedTrace = page.locator('[data-testid="agent-process-trace"][data-finish-reason="stopped"]').first();
    await expect(stoppedTrace).toBeVisible();
    await expect(stoppedTrace).toContainText("已停止生成");
    await expect(page.getByTestId("workspace-canvas")).toContainText("前半段核查内容已生成");

    // 刷新页面后仍保留半截回复与「已停止生成」标注
    await page.reload();
    await expect(page.getByTestId("workspace-canvas")).toContainText("前半段核查内容已生成");
    const reloadedStoppedTrace = page.locator(
      '[data-testid="agent-process-trace"][data-finish-reason="stopped"]',
    ).first();
    await expect(reloadedStoppedTrace).toBeVisible();
    await expect(reloadedStoppedTrace).toContainText("已停止生成");
  });

  test("11. Last-Event-ID zero-duplication resume across switch/reload and stopping transition state", async ({
    page,
  }) => {
    await loginAsStaff(page, OPERATOR_ACCOUNT, OPERATOR_PASSWORD);
    await expect(page.getByTestId("workspace-sidebar")).toBeVisible();

    // 通过 API 创建一个真实 Copilot 会话
    const createResp = await page.request.post("/api/v1/workspace/threads", {
      data: { title: "游标续传与停止过渡测试" },
    });
    expect(createResp.status()).toBe(201);
    const thread = (await createResp.json()) as {
      id: string;
      created_at: string;
      updated_at: string;
      title: string;
      subtitle: string;
    };

    const capturedLastEventIds: Array<string | null> = [];
    let releaseStoppingDone: (() => void) | null = null;

    await page.route(`**/api/v1/workspace/threads/${thread.id}/run/stop`, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ...thread,
          category: "Copilot",
          entity_type: null,
          entity_id: null,
          owner_staff_id: "STAFF-CS-001",
          assigned_role: "Operator",
          status: "chatting",
          risk_level: "neutral",
          risk_label: "自由对话",
          updated_at_label: "刚刚",
          is_running: true,
          run_status: "stopping",
          messages: [
            {
              id: "e2e-cur-u1",
              sender: "user",
              sender_name: "林晓",
              timestamp: "刚刚",
              text: "请核查这段文案并生成分析",
              created_at: thread.created_at,
            },
          ],
          evidence_summary: "",
          evidence_items: [],
          draft: null,
          copilot_draft: null,
          sent_messages: [],
          sent_summary: null,
          read_only_reason: null,
        }),
      });
      if (releaseStoppingDone) {
        releaseStoppingDone();
      }
    });

    await page.addInitScript(
      ({ targetId }) => {
        const win = globalThis as unknown as {
          fetch: typeof fetch;
          location: { origin: string };
          __wingsResumeHeaders?: Array<string | null>;
          __wingsStopCount?: number;
        };
        const origFetch = win.fetch.bind(win);
        const enc = new TextEncoder();
        const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
        win.__wingsResumeHeaders = [];
        win.__wingsStopCount = 0;

        win.fetch = async (input, init) => {
          const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
          const method = (
            init?.method ?? (typeof Request !== "undefined" && input instanceof Request ? input.method : "GET")
          ).toUpperCase();
          const pathname = new URL(url, win.location.origin).pathname;

          if (method === "POST" && pathname === `/api/v1/workspace/copilot/${targetId}/messages/stream`) {
            const stream = new ReadableStream({
              async start(ctrl) {
                ctrl.enqueue(
                  enc.encode(
                    `id: RUN-E2E-CUR:1\ndata: ${JSON.stringify({
                      type: "progress",
                      text: "正在检索考勤台账",
                      step_id: "cur-1",
                      status: "running",
                      kind: "tool",
                    })}\n\n`,
                  ),
                );
                ctrl.enqueue(
                  enc.encode(
                    `id: RUN-E2E-CUR:2\ndata: ${JSON.stringify({
                      type: "delta",
                      text: "第一段唯一正文，",
                    })}\n\n`,
                  ),
                );
                await sleep(15000);
                try {
                  ctrl.close();
                } catch {
                  // 已切走
                }
              },
            });
            return new Response(stream, {
              status: 200,
              headers: { "Content-Type": "text/event-stream" },
            });
          }

          if (method === "GET" && pathname === `/api/v1/workspace/threads/${targetId}/run/stream`) {
            const reqHeaders = new Headers(
              init?.headers ?? (typeof Request !== "undefined" && input instanceof Request ? input.headers : undefined),
            );
            const lastId = reqHeaders.get("Last-Event-ID");
            win.__wingsResumeHeaders?.push(lastId);

            const stream = new ReadableStream({
              async start(ctrl) {
                const nowIso = new Date().toISOString();
                if ((win.__wingsStopCount ?? 0) > 0) {
                  await sleep(220);
                  ctrl.enqueue(
                    enc.encode(
                      `id: RUN-E2E-CUR:4\ndata: ${JSON.stringify({
                        type: "done",
                        stopped: true,
                        finish_reason: "stopped",
                        thread: {
                          id: targetId,
                          category: "Copilot",
                          entity_type: null,
                          entity_id: null,
                          owner_staff_id: "STAFF-CS-001",
                          assigned_role: "Operator",
                          title: "游标续传与停止过渡测试",
                          subtitle: "已停止生成",
                          status: "chatting",
                          risk_level: "neutral",
                          risk_label: "自由对话",
                          created_at: nowIso,
                          updated_at: nowIso,
                          updated_at_label: "刚刚",
                          is_running: false,
                          run_status: "idle",
                          messages: [
                            {
                              id: "e2e-cur-u1",
                              sender: "user",
                              sender_name: "林晓",
                              timestamp: "刚刚",
                              text: "请核查这段文案并生成分析",
                              created_at: nowIso,
                            },
                            {
                              id: "e2e-cur-a1",
                              sender: "ai",
                              sender_name: "Wings 助手",
                              timestamp: "刚刚",
                              text: "第一段唯一正文，第二段增量正文。",
                              trace: {
                                steps: [
                                  {
                                    id: "cur-1",
                                    label: "已检索考勤台账",
                                    status: "done",
                                    kind: "tool",
                                  },
                                ],
                                duration_seconds: 1.5,
                                finish_reason: "stopped",
                              },
                              created_at: nowIso,
                            },
                          ],
                        },
                      })}\n\n`,
                    ),
                  );
                  ctrl.close();
                  return;
                }
                if (lastId === "RUN-E2E-CUR:2") {
                  ctrl.enqueue(
                    enc.encode(
                      `id: RUN-E2E-CUR:3\ndata: ${JSON.stringify({
                        type: "delta",
                        text: "第二段增量正文。",
                      })}\n\n`,
                    ),
                  );
                  await sleep(15000);
                  try {
                    ctrl.close();
                  } catch {
                    // 已刷新或停止
                  }
                  return;
                }
                if (lastId === "RUN-E2E-CUR:3") {
                  // 重复帧确认运行归属，刷新后的客户端应恢复原快照且不重复应用。
                  ctrl.enqueue(
                    enc.encode(
                      `id: RUN-E2E-CUR:3\ndata: ${JSON.stringify({
                        type: "delta",
                        text: "第二段增量正文。",
                      })}\n\n`,
                    ),
                  );
                  await sleep(15000);
                  try {
                    ctrl.close();
                  } catch {
                    // 已被停止中止
                  }
                  return;
                }
                ctrl.close();
              },
            });
            return new Response(stream, {
              status: 200,
              headers: { "Content-Type": "text/event-stream" },
            });
          }

          if (method === "POST" && pathname === `/api/v1/workspace/threads/${targetId}/run/stop`) {
            win.__wingsStopCount = (win.__wingsStopCount ?? 0) + 1;
          }

          return origFetch(input, init);
        };
      },
      { targetId: thread.id },
    );

    await page.reload();
    await expect(page.getByTestId(`thread-row-${thread.id}`)).toBeVisible();
    await page.getByTestId(`thread-row-${thread.id}`).click();
    await expect(page.getByTestId("workspace-composer-input")).toBeVisible();

    // 1) 发起流式提问，收到 id: RUN-E2E-CUR:2 的第一段正文
    await page.getByTestId("workspace-composer-input").fill("请核查这段文案并生成分析");
    await page.getByTestId("workspace-composer-send").click();
    await expect(page.getByTestId("streaming-ai-message")).toContainText("第一段唯一正文，");

    // 2) 切走再切回，服务端返回 is_running: true -> 携带 Last-Event-ID: RUN-E2E-CUR:2 续流且零重复
    await page.getByTestId(`thread-row-tkt-${seeded.triageTicketId}`).click();
    await expect(page.getByTestId("thread-detail-title")).toBeVisible();

    await page.route(`**/api/v1/workspace/threads/${thread.id}`, async (route) => {
      if (route.request().method() === "GET") {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            ...thread,
            category: "Copilot",
            entity_type: null,
            entity_id: null,
            owner_staff_id: "STAFF-CS-001",
            assigned_role: "Operator",
            status: "chatting",
            risk_level: "neutral",
            risk_label: "自由对话",
            updated_at_label: "刚刚",
            is_running: true,
            run_status: "running",
            messages: [
              {
                id: "e2e-cur-u1",
                sender: "user",
                sender_name: "林晓",
                timestamp: "刚刚",
                text: "请核查这段文案并生成分析",
                created_at: thread.created_at,
              },
            ],
            evidence_summary: "",
            evidence_items: [],
            draft: null,
            copilot_draft: null,
            sent_messages: [],
            sent_summary: null,
            read_only_reason: null,
          }),
        });
        return;
      }
      await route.continue();
    });

    await page.getByTestId(`thread-row-${thread.id}`).click();
    await expect(page.getByTestId("streaming-ai-message")).toContainText(
      "第一段唯一正文，第二段增量正文。",
    );
    const streamTextAfterSwitch =
      (await page.getByTestId("streaming-ai-message").textContent()) ?? "";
    expect(streamTextAfterSwitch.split("第一段唯一正文，").length - 1).toBe(1);

    const headersAfterSwitch = await page.evaluate(() => {
      const win = globalThis as unknown as { __wingsResumeHeaders?: Array<string | null> };
      return win.__wingsResumeHeaders ?? [];
    });
    capturedLastEventIds.push(...headersAfterSwitch);
    expect(capturedLastEventIds).toContain("RUN-E2E-CUR:2");

    // 3) 刷新页面后仍恢复缓存快照并携带 Last-Event-ID: RUN-E2E-CUR:3 续流
    await page.reload();
    await expect(page.getByTestId("streaming-ai-message")).toContainText(
      "第一段唯一正文，第二段增量正文。",
    );
    const headersAfterReload = await page.evaluate(() => {
      const win = globalThis as unknown as { __wingsResumeHeaders?: Array<string | null> };
      return win.__wingsResumeHeaders ?? [];
    });
    expect(headersAfterReload).toContain("RUN-E2E-CUR:3");

    // 4) 点击停止：后端返回 run_status='stopping'，验证「正在停止…」过渡态出现并在 done 后消失
    const donePromise = new Promise<void>((resolve) => {
      releaseStoppingDone = resolve;
    });
    await page.getByTestId("workspace-composer-stop").click();
    await donePromise;
    await expect(page.getByTestId("workspace-stopping-banner")).toContainText("正在停止…");
    await expect(page.getByTestId(`thread-stopping-indicator-${thread.id}`)).toContainText(
      "正在停止…",
    );
    await expect(page.getByTestId("workspace-composer-stop")).toBeDisabled();

    // 随后模拟终态 done 抵达，过渡态恢复并显示「已停止生成」
    await expect(page.getByTestId("workspace-toast")).toContainText("已停止生成", {
      timeout: 5000,
    });
    await expect(page.getByTestId("workspace-stopping-banner")).toHaveCount(0);
    await expect(page.getByTestId(`thread-stopping-indicator-${thread.id}`)).toHaveCount(0);
  });

  test("12. Interrupted traces (interrupted_by_restart & worker_crashed) show soft hints and one-click retry/continue", async ({
    page,
  }) => {
    await loginAsStaff(page, OPERATOR_ACCOUNT, OPERATOR_PASSWORD);
    await expect(page.getByTestId("workspace-sidebar")).toBeVisible();

    // 创建两条真实 Copilot 会话分别验证重启中断与崩溃中断
    const restartResp = await page.request.post("/api/v1/workspace/threads", {
      data: { title: "服务更新重启中断测试" },
    });
    expect(restartResp.status()).toBe(201);
    const restartThread = (await restartResp.json()) as {
      id: string;
      created_at: string;
      title: string;
    };

    const crashResp = await page.request.post("/api/v1/workspace/threads", {
      data: { title: "后台处理意外中断测试" },
    });
    expect(crashResp.status()).toBe(201);
    const crashThread = (await crashResp.json()) as {
      id: string;
      created_at: string;
      title: string;
    };

    const buildInterruptedDetail = (
      base: { id: string; created_at: string; title: string },
      reason: "interrupted_by_restart" | "worker_crashed",
      userText: string,
      partialText: string,
    ) => ({
      id: base.id,
      category: "Copilot",
      entity_type: null,
      entity_id: null,
      owner_staff_id: "STAFF-CS-001",
      assigned_role: "Operator",
      title: base.title,
      subtitle: reason === "interrupted_by_restart" ? "服务更新已暂停" : "处理意外中断",
      status: "chatting",
      risk_level: "neutral",
      risk_label: "自由对话",
      created_at: base.created_at,
      updated_at: base.created_at,
      updated_at_label: "刚刚",
      is_running: false,
      run_status: "idle",
      messages: [
        {
          id: `${base.id}-u1`,
          sender: "user",
          sender_name: "林晓",
          timestamp: "刚刚",
          text: userText,
          created_at: base.created_at,
        },
        {
          id: `${base.id}-a1`,
          sender: "ai",
          sender_name: "Wings 助手",
          timestamp: "刚刚",
          text: partialText,
          trace: {
            steps: [
              {
                id: "step-1",
                label: "已检索考勤与结算台账",
                status: "done",
                kind: "tool",
              },
              {
                id: "step-2",
                label: "正在生成合规建议",
                status: "running",
                kind: "writing",
              },
            ],
            duration_seconds: 2.3,
            finish_reason: reason,
          },
          created_at: base.created_at,
        },
      ],
      evidence_summary: "",
      evidence_items: [],
      draft: null,
      copilot_draft: null,
      sent_messages: [],
      sent_summary: null,
      read_only_reason: null,
    });

    const retriedPayloads: Array<{ threadId: string; content: string }> = [];

    await page.route(`**/api/v1/workspace/threads/${restartThread.id}`, async (route) => {
      if (route.request().method() === "GET") {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify(
            buildInterruptedDetail(
              restartThread,
              "interrupted_by_restart",
              "帮我继续核查这份招聘文案的合规风险",
              "已完成初步条款比对，正在整理修改建议。",
            ),
          ),
        });
        return;
      }
      await route.continue();
    });

    await page.route(`**/api/v1/workspace/threads/${crashThread.id}`, async (route) => {
      if (route.request().method() === "GET") {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify(
            buildInterruptedDetail(
              crashThread,
              "worker_crashed",
              "请核查张伟近 7 天考勤异常原因",
              "已读取考勤打卡记录，后台处理意外中断前已保留上述摘要。",
            ),
          ),
        });
        return;
      }
      await route.continue();
    });

    await page.route("**/api/v1/workspace/copilot/*/messages/stream", async (route) => {
      const url = new URL(route.request().url());
      const parts = url.pathname.split("/");
      const targetId = parts[parts.length - 3] ?? "";
      const body = route.request().postDataJSON() as { content?: string };
      retriedPayloads.push({ threadId: targetId, content: body.content ?? "" });
      const nowIso = new Date().toISOString();
      const donePayload = {
        type: "done",
        stopped: false,
        finish_reason: "completed",
        thread: {
          id: targetId,
          category: "Copilot",
          entity_type: null,
          entity_id: null,
          owner_staff_id: "STAFF-CS-001",
          assigned_role: "Operator",
          title: targetId === restartThread.id ? restartThread.title : crashThread.title,
          subtitle: "已完成重试恢复",
          status: "chatting",
          risk_level: "neutral",
          risk_label: "自由对话",
          created_at: nowIso,
          updated_at: nowIso,
          updated_at_label: "刚刚",
          is_running: false,
          run_status: "idle",
          messages: [
            {
              id: `${targetId}-u-retry`,
              sender: "user",
              sender_name: "林晓",
              timestamp: "刚刚",
              text: body.content ?? "",
              created_at: nowIso,
            },
            {
              id: `${targetId}-a-retry`,
              sender: "ai",
              sender_name: "Wings 助手",
              timestamp: "刚刚",
              text: "已恢复并完成全部核查分析。",
              trace: {
                steps: [
                  {
                    id: "retry-1",
                    label: "已恢复核查并生成完整答复",
                    status: "done",
                    kind: "writing",
                  },
                ],
                duration_seconds: 1.1,
                finish_reason: "completed",
              },
              created_at: nowIso,
            },
          ],
          evidence_summary: "",
          evidence_items: [],
          draft: null,
          copilot_draft: null,
          sent_messages: [],
          sent_summary: null,
          read_only_reason: null,
        },
      };
      await route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        body: `id: RUN-RETRY-1:1\ndata: ${JSON.stringify(donePayload)}\n\n`,
      });
    });

    await page.reload();

    // 1) 验证 interrupted_by_restart 柔和提示、零原始堆栈与一键重试
    await expect(page.getByTestId(`thread-row-${restartThread.id}`)).toBeVisible();
    await page.getByTestId(`thread-row-${restartThread.id}`).click();
    const restartTrace = page
      .locator('[data-testid="agent-process-trace"][data-finish-reason="interrupted_by_restart"]')
      .first();
    await expect(restartTrace).toBeVisible();
    await expect(restartTrace).toContainText("服务更新已暂停");
    await restartTrace.getByRole("button").click();
    await expect(page.getByTestId("agent-process-trace-interrupted-note")).toContainText(
      "服务更新重启，本次回复已暂停",
    );
    const restartBanner = page.getByTestId("thread-interrupted-banner");
    await expect(restartBanner).toBeVisible();
    await expect(restartBanner).toHaveAttribute("data-finish-reason", "interrupted_by_restart");
    await expect(page.getByTestId("workspace-canvas")).not.toContainText("Traceback");
    await expect(page.getByTestId("workspace-canvas")).not.toContainText("worker_crashed");

    await page.getByTestId("thread-retry-continue-btn").click();
    await expect(page.getByTestId("workspace-canvas")).toContainText("已恢复并完成全部核查分析。");
    expect(retriedPayloads[0]).toEqual({
      threadId: restartThread.id,
      content: "帮我继续核查这份招聘文案的合规风险",
    });

    // 2) 验证 worker_crashed 柔和提示、零原始堆栈与一键继续
    await expect(page.getByTestId(`thread-row-${crashThread.id}`)).toBeVisible();
    await page.getByTestId(`thread-row-${crashThread.id}`).click();
    const crashTrace = page
      .locator('[data-testid="agent-process-trace"][data-finish-reason="worker_crashed"]')
      .first();
    await expect(crashTrace).toBeVisible();
    await expect(crashTrace).toContainText("处理意外中断");
    await crashTrace.getByRole("button").click();
    await expect(page.getByTestId("agent-process-trace-interrupted-note")).toContainText(
      "后台处理意外中断，已保留当前进度",
    );
    const crashBanner = page.getByTestId("thread-interrupted-banner");
    await expect(crashBanner).toBeVisible();
    await expect(crashBanner).toHaveAttribute("data-finish-reason", "worker_crashed");
    await expect(page.getByTestId("workspace-canvas")).not.toContainText("Traceback");

    await page.getByTestId("thread-retry-continue-btn").click();
    await expect(page.getByTestId("workspace-canvas")).toContainText("已恢复并完成全部核查分析。");
    expect(retriedPayloads[1]).toEqual({
      threadId: crashThread.id,
      content: "请核查张伟近 7 天考勤异常原因",
    });
  });

  test("13. 401 force logout clears previous staff workspace state before re-login", async ({
    page,
  }) => {
    await loginAsStaff(page, OPERATOR_ACCOUNT, OPERATOR_PASSWORD);

    const searchInput = page.getByTestId("thread-search-input");
    await searchInput.fill("上一账号搜索词");
    await expect(searchInput).toHaveValue("上一账号搜索词");

    // 拦截工作区列表请求返回 401，模拟会话失效触发强制登出
    const threadsRoute = "**/api/v1/workspace/threads*";
    await page.route(threadsRoute, async (route) => {
      await route.fulfill({
        status: 401,
        contentType: "application/json",
        body: JSON.stringify({ detail: "unauthorized" }),
      });
    });
    await searchInput.fill("上一账号搜索词-触发刷新");
    await expect(page.getByTestId("staff-login-page")).toBeVisible();
    await expect(page.getByTestId("staff-login-page")).toContainText("会话已失效");
    await page.unroute(threadsRoute);

    // 同一标签页登录另一名员工，不得残留上一账号的搜索词或待确认会话
    await page.getByTestId("staff-account-input").fill(PEER_OPERATOR_ACCOUNT);
    await page.getByTestId("staff-password-input").fill(PEER_OPERATOR_PASSWORD);
    await page.getByTestId("staff-login-submit").click();
    await expect(page.getByTestId("workspace-sidebar")).toBeVisible();
    await expect(page.getByTestId("thread-search-input")).toHaveValue("");
    await expect(page.getByTestId(`thread-row-tkt-${seeded.triageTicketId}`)).toHaveCount(0);
    await expect(page.getByTestId("staff-display-name")).toHaveText("陈默");
  });
});

test("工单草稿在填写高影响审批说明后执行考勤更正并发送答复", async ({ page, request }) => {
  expect((await request.post("/api/v1/sandbox/reset")).ok()).toBeTruthy();
  const event = await request.post("/api/v1/events/ticket-messages", {
    data: {
      event_id: `e2e-shift-ticket-${Date.now()}`,
      worker_code: "WK-SZ-001",
      site_code: "SZ-BAOAN-01",
      content: "4月12日夜班下班缺卡，班次 SH-20260412-101 的核定工时更正为5小时。",
      occurred_at: "2026-04-15T10:05:00Z",
      execution: "sync",
    },
  });
  expect(event.ok()).toBeTruthy();
  const item = await event.json();
  expect(item.status).toBe("pending_approval");
  await loginAsStaff(page, OPERATOR_ACCOUNT, OPERATOR_PASSWORD);
  await page.getByTestId(`thread-row-tkt-${item.ticket_id}`).click();
  const draft = page.getByTestId("workspace-draft-card");
  await expect(draft).toContainText("考勤更正");
  await expect(draft).toContainText("高影响");
  await expect(draft).toContainText("建议结算差额 ¥130.00");
  const approve = draft.getByTestId("draft-confirm-btn");
  await expect(approve).toBeDisabled();
  await draft.getByLabel("核定工时").fill("6.00");
  await expect(draft).toContainText("建议结算差额 ¥156.00");
  await draft.getByLabel(/审批说明/).fill("复核站点门岗签到记录");
  await expect(approve).toBeEnabled();
  await approve.click();
  await expect(page.getByTestId("sent-summary-card")).toContainText("由 AI 智能助手生成");
});

test("工作会话展示考勤拟议动作并允许改参批准", async ({ page, request }) => {
  expect((await request.post("/api/v1/sandbox/reset")).ok()).toBeTruthy();
  await loginAsStaff(page, OPERATOR_ACCOUNT, OPERATOR_PASSWORD);
  await page.getByTestId("new-chat-btn").click();
  await page.getByTestId("workspace-composer-input").fill(
    "请为 WK-SZ-001 的班次 SH-20260412-101 更正考勤，核定工时更正为5小时。",
  );
  await page.getByTestId("workspace-composer-send").click();
  const card = page.getByTestId("action-confirm-card-ledger_write");
  await expect(card).toContainText("高影响");
  await expect(card).toContainText("建议结算差额 ¥130.00");
  const approve = card.getByTestId("action-confirm-btn-ledger_write");
  await expect(approve).toBeDisabled();
  await card.getByLabel("核定工时").fill("7.00");
  await expect(card).toContainText("建议结算差额 ¥182.00");
  await card.getByLabel(/审批说明/).fill("复核当班负责人签到记录");
  await expect(approve).toBeEnabled();
  await approve.click();
  await expect(card.getByTestId("action-confirm-resolved")).toHaveText("已执行");
  await expect(card).toContainText("建议结算差额 ¥182.00");
});

test("服务工单两步考勤补差卡支持工时联动重算差额并一次批准", async ({ page, request }) => {
  expect((await request.post("/api/v1/sandbox/reset")).ok()).toBeTruthy();
  const event = await request.post("/api/v1/events/ticket-messages", {
    data: {
      event_id: `e2e-twostep-ticket-${Date.now()}`,
      worker_code: "WK-SZ-001",
      site_code: "SZ-BAOAN-01",
      content:
        "4月12日夜班缺卡，班次 SH-20260412-101 的核定工时更正为5小时，并联动结算明细 PO-20260414-101 补差。",
      occurred_at: "2026-04-15T10:15:00Z",
      execution: "sync",
    },
  });
  expect(event.ok()).toBeTruthy();
  const item = await event.json();
  expect(item.status).toBe("pending_approval");

  await loginAsStaff(page, OPERATOR_ACCOUNT, OPERATOR_PASSWORD);
  await page.getByTestId(`thread-row-tkt-${item.ticket_id}`).click();
  const draft = page.getByTestId("workspace-draft-card");
  await expect(draft.getByTestId("ledger-proposal-correct_shift_record")).toContainText("步骤 1");
  await expect(draft.getByTestId("ledger-proposal-adjust_payout_item")).toContainText("步骤 2");
  await expect(draft).toContainText("建议结算差额 ¥130.00");

  // 修改第 1 步工时时，第 1 步建议差额与第 2 步调账金额即时联动重算
  await draft.getByLabel("核定工时").fill("6.00");
  await expect(draft).toContainText("建议结算差额 ¥156.00");
  await expect(draft.getByLabel("调账差额（元）")).toHaveValue("156.00");

  await draft.getByLabel(/审批说明/).fill("复核门岗签到并同步补差");
  await draft.getByTestId("draft-confirm-btn").click();
  await expect(page.getByTestId("sent-summary-card")).toContainText("由 AI 智能助手生成");
});
