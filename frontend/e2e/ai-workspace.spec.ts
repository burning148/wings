import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

const CASE_SPECIALIST_ACCOUNT = "lin.xiao@wings-hr.cn";
const CASE_SPECIALIST_PASSWORD = "wings-staff-123";
const COMPLIANCE_REVIEWER_ACCOUNT = "chen.mo@wings-hr.cn";
const COMPLIANCE_REVIEWER_PASSWORD = "wings-risk-123";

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
  escalateTicketId: string;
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
  expect(triageBody.assigned_role).toBe("CaseSpecialist");

  const escalateResp = await request.post("/api/v1/events/ticket-messages", {
    data: {
      event_id: `e2e-escalate-${suffix}`,
      worker_code: "WK-SH-004",
      site_code: "SH-PUDONG-02",
      content: "4月12日迟到扣款金额不对，请核查处理。",
      occurred_at: "2026-04-15T10:06:00Z",
      execution: "sync",
    },
  });
  expect(escalateResp.status()).toBe(200);
  const escalateBody = (await escalateResp.json()) as {
    ticket_id: string;
    assigned_role: string;
    status: string;
  };
  expect(escalateBody.status).toBe("pending_approval");
  expect(escalateBody.assigned_role).toBe("CaseSpecialist");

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
    escalateTicketId: escalateBody.ticket_id,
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

    await page.getByTestId("staff-account-input").fill(CASE_SPECIALIST_ACCOUNT);
    await page.getByTestId("staff-password-input").fill(CASE_SPECIALIST_PASSWORD);
    await page.getByTestId("staff-login-submit").click();

    await expect(page.getByTestId("workspace-sidebar")).toBeVisible();
    await expect(page.getByTestId("workspace-canvas")).toBeVisible();
    await assertZeroDemoChrome(page);

    await expect(page.getByTestId("new-chat-btn")).toContainText("新对话");
    await expect(page.getByTestId("thread-search-input")).toBeVisible();
    await expect(page.getByTestId("pending-section-heading")).toContainText("待你确认");
    await expect(page.getByTestId("recent-section-heading")).toContainText("近期记录");

    await expect(page.getByTestId("staff-display-name")).toHaveText("林晓");
    await expect(page.getByTestId("staff-role-title")).toHaveText("处置专员");
    await expect(page.getByTestId("logout-btn")).toBeVisible();

    await expect(page.getByTestId(`thread-row-tkt-${seeded.triageTicketId}`)).toBeVisible();
    await expect(page.getByTestId(`thread-row-tkt-${seeded.escalateTicketId}`)).toBeVisible();
  });

  test("2. Pending Triage: Evidence Collapse, Inline Edit, Chat Rewrite, Single-CTA Confirm", async ({
    page,
  }) => {
    await loginAsStaff(page, CASE_SPECIALIST_ACCOUNT, CASE_SPECIALIST_PASSWORD);

    const pendingGroup = page.locator(".ws-side-group", {
      has: page.getByTestId("pending-section-heading"),
    });
    const recentGroup = page.locator(".ws-side-group", {
      has: page.getByTestId("recent-section-heading"),
    });

    const threadRowTestId = `thread-row-tkt-${seeded.triageTicketId}`;
    await pendingGroup.getByTestId(threadRowTestId).click();

    await expect(page.getByTestId("workspace-draft-card")).toBeVisible();

    // Evidence collapse summary renders -> click to expand clean business cards (zero tech leaks)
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

    // Inline edit draft textarea -> indicator updates to 已微调
    const draftTextarea = page.getByTestId("draft-textarea");
    const initialDraft = await draftTextarea.inputValue();
    expect(initialDraft.length).toBeGreaterThan(10);
    await draftTextarea.fill(`${initialDraft}（专员补充：请留意个人中心通知）`);
    await expect(page.getByTestId("draft-edit-indicator")).toContainText("已微调");

    // Natural-language rewrite command via bottom composer -> rewrites draft without auto-sending
    const composer = page.getByTestId("workspace-composer-input");
    await composer.fill("语气柔和一些，加上明天前处理");
    await page.getByTestId("workspace-composer-send").click();

    await expect(page.getByTestId("workspace-canvas")).toContainText(/脱敏|护栏/);
    await expect(draftTextarea).toHaveValue(/明天/);
    await expect(page.getByTestId("sent-summary-card")).toHaveCount(0);
    await expect(pendingGroup.getByTestId(threadRowTestId)).toBeVisible();

    // Single primary confirm button -> resolves thread and moves it from 待你确认 to 近期记录
    await page.getByTestId("draft-confirm-btn").click();
    await expect(page.getByTestId("sent-summary-card")).toBeVisible();
    await expect(page.getByTestId("workspace-canvas")).toContainText("已确认");
    await expect(page.getByTestId("draft-confirm-btn")).toHaveCount(0);

    await expect(pendingGroup.getByTestId(threadRowTestId)).toHaveCount(0);
    await expect(recentGroup.getByTestId(threadRowTestId)).toBeVisible();
  });

  test("3. Escalate to ComplianceReviewer, Read-Only Lock, and Cross-Account Handoff", async ({
    page,
  }) => {
    await loginAsStaff(page, CASE_SPECIALIST_ACCOUNT, CASE_SPECIALIST_PASSWORD);

    const pendingGroup = page.locator(".ws-side-group", {
      has: page.getByTestId("pending-section-heading"),
    });
    const recentGroup = page.locator(".ws-side-group", {
      has: page.getByTestId("recent-section-heading"),
    });

    const escalateRowTestId = `thread-row-tkt-${seeded.escalateTicketId}`;
    await pendingGroup.getByTestId(escalateRowTestId).click();
    await expect(page.getByTestId("workspace-draft-card")).toBeVisible();

    // Send natural-language escalation instruction -> renders ActionConfirmCard without executing yet
    await page
      .getByTestId("workspace-composer-input")
      .fill("这条涉及劳动仲裁风险，转交风控审核员处理");
    await page.getByTestId("workspace-composer-send").click();

    const confirmCard = page.getByTestId("action-confirm-card-escalate");
    const confirmEscalateBtn = page.getByTestId("action-confirm-btn-escalate");
    await expect(confirmCard).toBeVisible();
    await expect(confirmEscalateBtn).toBeVisible();

    // Click confirm -> CaseSpecialist becomes read-only and draft controls lock
    await confirmEscalateBtn.click();
    await expect(page.getByTestId("action-confirm-resolved")).toContainText("已执行");
    await expect(page.getByTestId("thread-readonly-banner")).toContainText("升级转交风控审核员");
    await expect(page.getByTestId("draft-textarea")).toHaveCount(0);
    await expect(page.getByTestId("draft-confirm-btn")).toHaveCount(0);
    await expect(page.getByTestId("workspace-composer-input")).toBeDisabled();

    await expect(pendingGroup.getByTestId(escalateRowTestId)).toHaveCount(0);
    await expect(recentGroup.getByTestId(escalateRowTestId)).toBeVisible();

    // Logout and login as ComplianceReviewer (陈默)
    await page.getByTestId("logout-btn").click();
    await expect(page.getByTestId("staff-login-page")).toBeVisible();

    await page.getByTestId("staff-account-input").fill(COMPLIANCE_REVIEWER_ACCOUNT);
    await page.getByTestId("staff-password-input").fill(COMPLIANCE_REVIEWER_PASSWORD);
    await page.getByTestId("staff-login-submit").click();

    await expect(page.getByTestId("staff-display-name")).toHaveText("陈默");
    await expect(page.getByTestId("staff-role-title")).toHaveText("风控审核员");

    const reviewerPendingGroup = page.locator(".ws-side-group", {
      has: page.getByTestId("pending-section-heading"),
    });
    await expect(reviewerPendingGroup.getByTestId(escalateRowTestId)).toBeVisible();
    await expect(
      reviewerPendingGroup.getByTestId(`thread-row-cr-${seeded.complianceReviewId}`),
    ).toBeVisible();

    await reviewerPendingGroup.getByTestId(escalateRowTestId).click();
    await expect(page.getByTestId("thread-readonly-banner")).toHaveCount(0);
    await expect(page.getByTestId("draft-confirm-btn")).toBeEnabled();
  });

  test("4. Free Copilot (+ 新对话): Worker Fact Lookup and Ad-Hoc Compliance Pre-Review", async ({
    page,
  }) => {
    await loginAsStaff(page, CASE_SPECIALIST_ACCOUNT, CASE_SPECIALIST_PASSWORD);

    // Click + 新对话 -> empty state + 3 starter prompts
    await page.getByTestId("new-chat-btn").click();
    await expect(page.getByTestId("copilot-empty-state")).toBeVisible();
    await expect(page.getByTestId("copilot-starter-0")).toBeVisible();
    await expect(page.getByTestId("copilot-starter-1")).toBeVisible();
    await expect(page.getByTestId("copilot-starter-2")).toBeVisible();

    // Cross-entity read-only query for worker attendance & payouts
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

    // Ad-hoc compliance pre-review in a new Copilot conversation -> rewrite card + copy button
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

    // Reload browser -> persisted copilot_draft restores compliance rewrite card & diffs
    await page.reload();
    const recentGroup = page.locator(".ws-side-group", {
      has: page.getByTestId("recent-section-heading"),
    });
    await recentGroup.locator('[data-testid^="thread-row-WT-"]').first().click();
    await expect(page.getByTestId("copilot-draft-card")).toBeVisible();
    await expect(page.getByTestId("copilot-draft-card").locator(".ws-diff-item").first()).toBeVisible();
    await expect(page.getByTestId("copilot-draft-textarea")).toHaveValue(rewrittenText);
  });
});
