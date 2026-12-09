import { expect, test, type Page } from "@playwright/test";

const DEMO_TOKEN = process.env.WINGS_E2E_TOKEN ?? "playwright-demo-token";

async function openWorkbenchAndReset(page: Page): Promise<void> {
  await page.goto(`/?token=${encodeURIComponent(DEMO_TOKEN)}`);
  await expect(page.getByTestId("workbench-topbar")).toBeVisible();
  await expect(page.getByTestId("budget-banner")).toBeVisible();

  // Switch to CaseSpecialist baseline role
  await page.getByTestId("role-btn-CaseSpecialist").click();

  // Trigger real POST /api/v1/sandbox/reset via UI
  const resetBtn = page.getByTestId("reset-sandbox-btn");
  await expect(resetBtn).toBeEnabled();
  await resetBtn.click();
  await expect(page.getByTestId("workbench-toast")).toContainText("Demo Sandbox 已重置");
}

async function dispatchPresetScenario(page: Page, scenarioCode: string): Promise<string> {
  await page.getByTestId("open-simulator-btn").click();
  await expect(page.getByTestId("event-simulator-modal")).toBeVisible();
  await page.getByTestId(`dispatch-scenario-${scenarioCode}`).click();

  // Modal closes, AG-UI live stream auto-expands and streams real steps
  await expect(page.getByTestId("event-simulator-modal")).toBeHidden();
  await expect(page.getByTestId("agui-stream-panel")).toBeVisible();

  // Wait for AG-UI run to finish and land in cockpit
  await expect(page.getByTestId("approval-cockpit")).toBeVisible();
  await expect(page.getByTestId("agui-stream-steps")).toContainText(/RUN_FINISHED|INTERRUPT/, {
    timeout: 20_000,
  });

  const entityId = (await page.getByTestId("cockpit-entity-id").textContent())?.trim() ?? "";
  expect(entityId.length).toBeGreaterThan(0);
  return entityId;
}

test.describe("Wings Variant A Workbench — Real Backend Zero-Cost E2E Smoke", () => {
  test("1. Sandbox Reset + Modal Simulator (deferred) -> AG-UI auto-expands -> Pending Queue + Reload recovery", async ({
    page,
  }) => {
    await openWorkbenchAndReset(page);

    // Verify Modal Simulator loads all 10 single-sourced preset scenarios
    await page.getByTestId("open-simulator-btn").click();
    await expect(page.getByTestId("event-simulator-modal")).toBeVisible();
    await expect(page.getByTestId("simulator-tab-presets")).toContainText("预置 10 剧本 (10)");
    await page.getByTestId("simulator-close-btn").click();

    // Dispatch C-side missing-clock discrepancy scenario (execution=deferred -> 202 -> AG-UI SSE)
    const ticketId = await dispatchPresetScenario(page, "SCN-04-MISSING-CLOCK-MULTITURN");

    // Verify AG-UI stream rendered real tool execution and landed in pending_approval queue
    await expect(page.getByTestId("agui-stream-steps")).toContainText("TOOL_CALL_RESULT");
    await expect(page.getByTestId(`queue-item-${ticketId}`)).toBeVisible();
    await expect(page.getByTestId(`queue-item-${ticketId}`)).toHaveAttribute(
      "data-assigned-role",
      "CaseSpecialist",
    );
    await expect(page.getByTestId(`queue-item-${ticketId}`)).toHaveAttribute(
      "data-risk-level",
      "medium",
    );

    // Open Right Slide-over Drawer for EvidenceCitation & Audit Trace
    await page.getByTestId("open-evidence-drawer-btn").click();
    await expect(page.getByTestId("slide-over-drawer")).toBeVisible();
    await expect(page.getByTestId("drawer-citation-card").first()).toContainText("后置核验一致");
    await page.getByTestId("drawer-tab-trace").click();
    await expect(page.getByTestId("drawer-audit-event").first()).toBeVisible();
    await page.getByTestId("drawer-close-btn").click();

    // Reload browser page -> verify state & AG-UI trace survive refresh from PostgreSQL
    await page.reload();
    await expect(page.getByTestId("cockpit-entity-id")).toHaveText(ticketId);
    // Collapsed by default after normal reload; expanding recovers from agent_run_traces
    await expect(page.getByTestId("agui-stream-panel")).toBeHidden();
    await page.getByTestId("toggle-agui-btn").click();
    await expect(page.getByTestId("agui-stream-panel")).toBeVisible();
    await expect(page.getByTestId("agui-stream-panel")).toContainText("无损恢复");
    await expect(page.getByTestId("agui-stream-steps")).toContainText("TOOL_CALL_RESULT");
  });

  test("2. Strict Role Gate: wrong role disables UI actions AND backend rejects direct cross-role request with 403", async ({
    page,
    request,
  }) => {
    await openWorkbenchAndReset(page);

    // Default queue is role-filtered (`onlyMyRole=true`)
    const onlyMyRoleCheckbox = page.getByTestId("only-my-role-checkbox");
    await expect(onlyMyRoleCheckbox).toBeChecked();

    // Dispatch medium CaseSpecialist Ticket
    const ticketId = await dispatchPresetScenario(page, "SCN-04-MISSING-CLOCK-MULTITURN");
    const queueItem = page.getByTestId(`queue-item-${ticketId}`);
    await expect(queueItem).toBeVisible();
    const approvalId = await queueItem.getAttribute("data-approval-id");
    expect(approvalId).toBeTruthy();

    // Switch to wrong role (ComplianceReviewer on a CaseSpecialist approval)
    await page.getByTestId("role-btn-ComplianceReviewer").click();

    // Under default role-filtered queue (`onlyMyRole=true`), CaseSpecialist item is hidden
    await expect(queueItem).toBeHidden();

    // Unchecking `onlyMyRole` reveals cross-role item in read-only mode
    await onlyMyRoleCheckbox.uncheck();
    await expect(queueItem).toBeVisible();
    await expect(queueItem).toContainText("跨角色只读");

    // UI shows clear read-only Role Gate banner and disables all approval buttons
    await expect(page.getByTestId("role-gate-banner")).toBeVisible();
    await expect(page.getByTestId("action-approve-btn")).toBeDisabled();
    await expect(page.getByTestId("action-edit-approve-btn")).toBeDisabled();
    await expect(page.getByTestId("action-reject-takeover-btn")).toBeDisabled();
    await expect(page.getByTestId("action-escalate-btn")).toBeHidden();

    // Direct cross-role API call MUST be rejected by backend with 403 Forbidden
    const deniedResp = await request.post(`/api/v1/approvals/${approvalId}/actions`, {
      headers: {
        Authorization: `Bearer ${DEMO_TOKEN}`,
        "X-Wings-Actor-Role": "ComplianceReviewer",
      },
      data: {
        action: "approve",
        finalize_takeover: false,
      },
    });
    expect(deniedResp.status()).toBe(403);
  });

  test("3. All 4 HITL approval actions: Approve, Edit & Approve (Diff), Reject & Takeover (human label), Escalate", async ({
    page,
  }) => {
    await openWorkbenchAndReset(page);

    // 3A. Approve (plain adopt -> ai_approved label)
    const tApprove = await dispatchPresetScenario(page, "SCN-04-MISSING-CLOCK-MULTITURN");
    await expect(page.getByTestId("action-approve-btn")).toBeEnabled();
    await page.getByTestId("action-approve-btn").click();
    await expect(page.getByTestId("workbench-toast")).toContainText("已执行 Approve");
    await expect(page.getByTestId("outbound-ai-label").first()).toContainText(
      "【由 AI 智能助手生成】",
    );
    await expect(page.getByTestId(`queue-item-${tApprove}`)).toBeHidden();

    // 3B. Edit & Approve -> verifies live Diff preview, AuditEvent diff, and AI-assisted label
    await dispatchPresetScenario(page, "SCN-04-MISSING-CLOCK-MULTITURN");
    const replyBox = page.getByTestId("disposition-reply-textarea");
    const editedReply =
      "您好，处置专员已与宝安分拣站点核对您的4月12日夜班出勤情况，预计今日18:00前为您更新核定工时并发出核算明细。";
    await replyBox.fill(editedReply);

    await expect(page.getByTestId("disposition-diff-preview")).toBeVisible();
    await expect(page.getByTestId("action-approve-btn")).toBeDisabled();
    await page.getByTestId("action-edit-approve-btn").click();
    await expect(page.getByTestId("workbench-toast")).toContainText("已执行 Edit & Approve");
    await expect(page.getByTestId("outbound-message-card").first()).toContainText(editedReply);
    await expect(page.getByTestId("outbound-ai-label").first()).toContainText(
      "AI 辅助生成并经人工审核",
    );
    await page.getByTestId("open-trace-drawer-btn").click();
    await expect(page.getByTestId("slide-over-drawer")).toContainText("approval_edited_approved");
    await expect(page.getByTestId("slide-over-drawer")).toContainText("edit_diff");
    await page.getByTestId("drawer-close-btn").click();

    // 3C. Reject & Takeover -> human-authored reply with explicit human label
    await dispatchPresetScenario(page, "SCN-04-MISSING-CLOCK-MULTITURN");
    await page.getByTestId("action-reject-takeover-btn").click();
    await expect(page.getByTestId("takeover-modal")).toBeVisible();
    await page.getByTestId("takeover-reason-input").fill("由处置专员直接电话核实后人工回复");
    const humanReply = "您好，我已致电宝安分拣站点主管确认您的夜班出勤，工时补录流程已受理。";
    await page.getByTestId("takeover-reply-textarea").fill(humanReply);
    await page.getByTestId("confirm-takeover-btn").click();

    await expect(page.getByTestId("workbench-toast")).toContainText("Reject & Takeover");
    await expect(page.getByTestId("outbound-message-card").first()).toContainText(humanReply);
    await expect(page.getByTestId("outbound-ai-label").first()).toContainText("人工专员");

    // 3D. Escalate -> reassigns in-place CaseSpecialist -> ComplianceReviewer (remains pending)
    const tEscalate = await dispatchPresetScenario(page, "SCN-04-MISSING-CLOCK-MULTITURN");
    await expect(page.getByTestId("action-escalate-btn")).toBeEnabled();
    await page.getByTestId("action-escalate-btn").click();
    await expect(page.getByTestId("workbench-toast")).toContainText("ComplianceReviewer");

    // Under default role-filtered queue (`onlyMyRole=true`), escalated item leaves CaseSpecialist's queue
    const escalatedQueueItem = page.getByTestId(`queue-item-${tEscalate}`);
    await expect(escalatedQueueItem).toBeHidden();
    // CaseSpecialist now locked out by Role Gate
    await expect(page.getByTestId("role-gate-banner")).toBeVisible();
    // Toggle off `onlyMyRole` to inspect cross-role escalated item, then switch to ComplianceReviewer
    await page.getByTestId("only-my-role-checkbox").uncheck();
    await expect(escalatedQueueItem).toBeVisible();
    await expect(escalatedQueueItem).toHaveAttribute("data-assigned-role", "ComplianceReviewer");
    await expect(escalatedQueueItem).toHaveAttribute("data-risk-level", "high");
    await page.getByTestId("only-my-role-checkbox").check();
    // Switch to ComplianceReviewer -> visible in default role-filtered queue & unlocked
    await page.getByTestId("role-gate-switch-btn").click();
    await expect(escalatedQueueItem).toBeVisible();
    await expect(page.getByTestId("action-approve-btn")).toBeEnabled();
  });

  test("4. Concurrent pending new message triggers deterministic escalation to high / ComplianceReviewer with 新消息 highlight", async ({
    page,
  }) => {
    await openWorkbenchAndReset(page);

    // Step 1: Dispatch SCN-06 initial message -> lands in pending_approval (medium / CaseSpecialist)
    const ticketId = await dispatchPresetScenario(page, "SCN-06-CONCURRENT-ESCALATION");
    const queueItem = page.getByTestId(`queue-item-${ticketId}`);
    await expect(queueItem).toBeVisible();
    await expect(queueItem).toHaveAttribute("data-assigned-role", "CaseSpecialist");
    await expect(queueItem).toHaveAttribute("data-risk-level", "medium");

    // Step 2: Open Modal Simulator and fire concurrent pending follow-up with 12333
    await page.getByTestId("open-simulator-btn").click();
    await expect(page.getByTestId("event-simulator-modal")).toBeVisible();
    await page.getByTestId("dispatch-followup-SCN-06-CONCURRENT-ESCALATION").click();

    // Verify 200 OK deterministic escalation (zero LLM re-run) updates queue & cockpit immediately
    await expect(page.getByTestId("workbench-toast")).toContainText("确定性升危");
    // Under default `onlyMyRole=true`, reassigned item moves out of CaseSpecialist's queue;
    // toggling off `onlyMyRole` reveals the escalated item with 新消息 badge
    await expect(queueItem).toBeHidden();
    await page.getByTestId("only-my-role-checkbox").uncheck();
    await expect(queueItem).toBeVisible();
    await expect(queueItem).toHaveAttribute("data-risk-level", "high");
    await expect(queueItem).toHaveAttribute("data-assigned-role", "ComplianceReviewer");
    await expect(queueItem.getByTestId("badge-new-message")).toHaveText("新消息");

    // Cockpit highlights the new pending message & enforces ComplianceReviewer Role Gate
    await expect(page.getByTestId("banner-new-pending-message")).toBeVisible();
    await expect(page.getByTestId("timeline-new-pending-msg")).toContainText("12333");
    await expect(page.getByTestId("role-gate-banner")).toBeVisible();
  });
});
