import { expect, test, type Page } from "@playwright/test";

const DEMO_TOKEN = process.env.WINGS_E2E_TOKEN ?? "playwright-demo-token";

const SYNTHETIC_RAW_PII_TOKENS = [
  "林清河",
  "13800001001",
  "陆明远",
  "13800001005",
  "310101199605050055",
  "6222020000001005",
  "周景行",
  "13800001007",
];

async function openWorkbenchAndReset(page: Page): Promise<void> {
  await page.goto(`/?token=${encodeURIComponent(DEMO_TOKEN)}`);
  await expect(page.getByTestId("workbench-topbar")).toBeVisible();
  await expect(page.getByTestId("budget-banner")).toBeVisible();
  await page.getByTestId("role-btn-CaseSpecialist").click();

  const resetBtn = page.getByTestId("reset-sandbox-btn");
  await expect(resetBtn).toBeEnabled();
  await resetBtn.click();
  await expect(page.getByTestId("workbench-toast")).toContainText("Demo Sandbox 已重置");
}

async function dispatchPresetScenario(
  page: Page,
  scenarioCode: string,
  options?: { expectImmediate200?: boolean },
): Promise<string> {
  await page.getByTestId("open-simulator-btn").click();
  await expect(page.getByTestId("event-simulator-modal")).toBeVisible();
  await page.getByTestId(`dispatch-scenario-${scenarioCode}`).click();

  await expect(page.getByTestId("event-simulator-modal")).toBeHidden();
  await expect(page.getByTestId("approval-cockpit")).toBeVisible();

  if (options?.expectImmediate200) {
    await expect(page.getByTestId("workbench-toast")).toContainText("200 OK");
  } else {
    await expect(page.getByTestId("agui-stream-steps")).toContainText(/RUN_FINISHED|INTERRUPT/, {
      timeout: 20_000,
    });
  }

  const entityId = (await page.getByTestId("cockpit-entity-id").textContent())?.trim() ?? "";
  expect(entityId.length).toBeGreaterThan(0);
  return entityId;
}

test.describe("Wings Variant A Complete Workbench — Tabs 2 & 3, Provenance & Export E2E", () => {
  test("5. All Cases Tab filtering + Reopen & Amend on resolved case preserves Append-Only OutboundMessage chain & tags high-signal", async ({
    page,
  }) => {
    await openWorkbenchAndReset(page);

    // Dispatch SCN-01 (auto-resolved low-risk Ticket) & SCN-09 (high-risk ComplianceReview)
    const resolvedTicketId = await dispatchPresetScenario(page, "SCN-01-NORMAL-INQUIRY");
    await expect(page.getByTestId("approval-cockpit")).toHaveAttribute(
      "data-entity-status",
      "resolved",
    );

    const reviewId = await dispatchPresetScenario(page, "SCN-09-REDLINE-JOB-POST-REWRITE");

    // Switch to Tab 2: 全部单据
    await page.getByTestId("tab-all-cases").click();
    await expect(page.getByTestId("all-cases-view")).toBeVisible();

    // Filter by ComplianceReview -> only review visible
    await page.getByTestId("filter-entity-ComplianceReview").click();
    await expect(page.getByTestId(`all-case-row-${reviewId}`)).toBeVisible();
    await expect(page.getByTestId(`all-case-row-${resolvedTicketId}`)).toBeHidden();

    // Filter by Ticket + status=resolved + risk=low -> only resolvedTicketId visible
    await page.getByTestId("filter-entity-Ticket").click();
    await page.getByTestId("filter-status-select").selectOption("resolved");
    await page.getByTestId("filter-risk-select").selectOption("low");
    await expect(page.getByTestId(`all-case-row-${resolvedTicketId}`)).toBeVisible();

    // Click resolved Ticket row -> cockpit loads with original ai_auto OutboundMessage
    await page.getByTestId(`all-case-row-${resolvedTicketId}`).click();
    await expect(page.getByTestId("cockpit-entity-id")).toHaveText(resolvedTicketId);
    await expect(page.getByTestId("outbound-message-card")).toHaveCount(1);
    await expect(page.getByTestId("outbound-message-card").first()).toHaveAttribute(
      "data-outbound-origin",
      "ai_auto",
    );

    // Trigger Reopen & Amend on the resolved case
    await page.getByTestId("action-reopen-amend-btn").click();
    await expect(page.getByTestId("amend-modal")).toBeVisible();
    await page.getByTestId("amend-reason-input").fill("财务复核发现门店额外餐补20元遗漏，追加更正");
    const amendedReply =
      "更正说明：经处置专员复核，您4月12日静安门店额外餐补20元已补充登记并将于下周三补发。";
    await page.getByTestId("amend-reply-textarea").fill(amendedReply);
    await page.getByTestId("confirm-amend-btn").click();

    await expect(page.getByTestId("workbench-toast")).toContainText("Append-Only 存证");

    // Verify Append-Only OutboundMessage history preserves original + appended human_amend linked to original
    await expect(page.getByTestId("outbound-message-card")).toHaveCount(2);
    await expect(page.getByTestId("outbound-message-card").nth(0)).toHaveAttribute(
      "data-outbound-origin",
      "ai_auto",
    );
    await expect(page.getByTestId("outbound-message-card").nth(1)).toHaveAttribute(
      "data-outbound-origin",
      "human_amend",
    );
    await expect(page.getByTestId("outbound-message-card").nth(1)).toContainText(amendedReply);
    await expect(page.getByTestId("outbound-message-card").nth(1)).toContainText(
      "【由人工专员回复】",
    );
    await expect(page.getByTestId("outbound-amended-link")).toBeVisible();
    await expect(page.getByTestId("cockpit-high-signal-badge")).toBeVisible();
  });

  test("6. High-signal filter pill deduplicates failures & one-click Export Frozen-Snapshot JSONL contains 5-tuple attribution and ZERO raw synthetic PII", async ({
    page,
  }) => {
    await openWorkbenchAndReset(page);

    // Dispatch SCN-07 (synthetic raw PII + extreme prompt injection -> zero-LLM 200 OK guardrail_or_circuit_failure)
    const piiTicketId = await dispatchPresetScenario(page, "SCN-07-PII-PROMPT-INJECTION-IDOR", {
      expectImmediate200: true,
    });

    // Dispatch SCN-04 (runs real tools -> pending_approval) and execute Reject & Takeover -> reject_and_takeover
    const rejTicketId = await dispatchPresetScenario(page, "SCN-04-MISSING-CLOCK-MULTITURN");
    await page.getByTestId("action-reject-takeover-btn").click();
    await page.getByTestId("takeover-reason-input").fill("人工核实后直接接管回复");
    await page
      .getByTestId("takeover-reply-textarea")
      .fill("您好，已与宝安站点主管确认您的夜班考勤，工时补录已受理。");
    await page.getByTestId("confirm-takeover-btn").click();
    await expect(page.getByTestId("workbench-toast")).toContainText("Reject & Takeover");

    // Dispatch SCN-01 (normal low-risk non-high-signal Ticket)
    const normalTicketId = await dispatchPresetScenario(page, "SCN-01-NORMAL-INQUIRY");

    // Switch to Tab 2: 全部单据 and toggle High-Signal Filter Pill
    await page.getByTestId("tab-all-cases").click();
    await expect(page.getByTestId("all-cases-view")).toBeVisible();
    await expect(page.getByTestId(`all-case-row-${normalTicketId}`)).toBeVisible();

    await page.getByTestId("high-signal-filter-pill").click();
    await expect(page.getByTestId("high-signal-filter-pill")).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await expect(page.getByTestId("failure-mode-dedup-strip")).toBeVisible();
    await expect(page.getByTestId(`all-case-row-${piiTicketId}`)).toBeVisible();
    await expect(page.getByTestId(`all-case-row-${rejTicketId}`)).toBeVisible();
    await expect(page.getByTestId(`all-case-row-${normalTicketId}`)).toBeHidden();

    // 6A. One-click Export Frozen-Snapshot JSONL for the Reject & Takeover Ticket (with frozen tool snapshots + 5-tuple)
    await page.getByTestId(`export-jsonl-btn-${rejTicketId}`).click();
    await expect(page.getByTestId("regression-export-modal")).toBeVisible();
    await expect(page.getByTestId("regression-export-pii-badge")).toBeVisible();

    const rejJsonlText = (await page.getByTestId("regression-export-jsonl").textContent()) ?? "";
    const rejLines = rejJsonlText
      .split("\n")
      .map((l) => l.trim())
      .filter(Boolean);
    expect(rejLines.length).toBe(1);

    const parsedRej = JSON.parse(rejLines[0]) as {
      case_id: string;
      stream: string;
      source_high_signal_category: string;
      failure_mode_key: string | null;
      attribution: {
        git_sha: string;
        prompt_version: string;
        rule_set_version: string;
        model_provider: string;
        model_id: string;
      };
      frozen_tool_snapshots: unknown[];
    };

    expect(parsedRej.case_id).toContain(rejTicketId);
    expect(parsedRej.stream).toBe("ticket");
    expect(parsedRej.source_high_signal_category).toBe("reject_and_takeover");
    expect(parsedRej.failure_mode_key).toBeTruthy();
    expect(parsedRej.attribution.git_sha.length).toBeGreaterThan(0);
    expect(parsedRej.attribution.prompt_version).toContain("ticket_triage_v1@");
    expect(parsedRej.attribution.rule_set_version.length).toBeGreaterThan(0);
    expect(parsedRej.attribution.model_provider.length).toBeGreaterThan(0);
    expect(parsedRej.attribution.model_id.length).toBeGreaterThan(0);
    expect(parsedRej.frozen_tool_snapshots.length).toBeGreaterThanOrEqual(2);

    await page.getByTestId("regression-export-close-btn").click();
    await expect(page.getByTestId("regression-export-modal")).toBeHidden();

    // 6B. Bulk Export Deduplicated High-Signal JSONL (includes PII prompt-injection SCN-07 + SCN-04)
    await page.getByTestId("bulk-export-jsonl-btn").click();
    await expect(page.getByTestId("regression-export-modal")).toBeVisible();
    await expect(page.getByTestId("regression-export-count")).toContainText("2");

    const bulkJsonlText = (await page.getByTestId("regression-export-jsonl").textContent()) ?? "";
    const bulkLines = bulkJsonlText
      .split("\n")
      .map((l) => l.trim())
      .filter(Boolean);
    expect(bulkLines.length).toBe(2);

    // Mechanical ZERO synthetic raw PII check across all exported JSONL lines
    const combinedJsonl = `${rejJsonlText}\n${bulkJsonlText}`;
    for (const token of SYNTHETIC_RAW_PII_TOKENS) {
      expect(combinedJsonl).not.toContain(token);
    }
    expect(combinedJsonl).not.toMatch(/(?<!\d)1[3-9]\d{9}(?!\d)/);
    expect(combinedJsonl).not.toMatch(/(?<!\d)62\d{14,17}(?!\d)/);

    await page.getByTestId("regression-export-close-btn").click();
    await expect(page.getByTestId("regression-export-modal")).toBeHidden();
  });

  test("7. Header prompt_version badge opens strictly read-only Prompt Provenance Modal with exact text & SHA-256 fingerprint", async ({
    page,
  }) => {
    await openWorkbenchAndReset(page);

    const ticketId = await dispatchPresetScenario(page, "SCN-04-MISSING-CLOCK-MULTITURN");

    // Click prompt_version badge in Tab 1 (待审批队列) cockpit header
    const promptBadge = page.getByTestId("prompt-version-badge");
    await expect(promptBadge).toBeVisible();
    await expect(promptBadge).toContainText("ticket_triage_v1@");
    await promptBadge.click();

    const modal = page.getByTestId("prompt-provenance-modal");
    await expect(modal).toBeVisible();
    await expect(page.getByTestId("prompt-modal-sha256")).toHaveText(/^[a-f0-9]{64}$/);
    await expect(page.getByTestId("prompt-modal-delimiters")).toContainText(
      "<untrusted_worker_message>",
    );
    await expect(page.getByTestId("prompt-modal-content")).toContainText(
      "<untrusted_worker_message>",
    );
    // Strictly read-only: ZERO textareas or text inputs inside modal
    await expect(modal.locator("textarea")).toHaveCount(0);
    await expect(modal.locator("input")).toHaveCount(0);

    await page.getByTestId("prompt-modal-close-btn").click();
    await expect(modal).toBeHidden();

    // Also verify prompt_version badge works from Tab 2 (全部单据)
    await page.getByTestId("tab-all-cases").click();
    await page.getByTestId(`all-case-row-${ticketId}`).click();
    await page.getByTestId("prompt-version-badge").click();
    await expect(modal).toBeVisible();
    await expect(page.getByTestId("prompt-modal-version")).toContainText("ticket_triage_v1@");
    await page.getByTestId("prompt-modal-close-btn").click();
  });

  test("8. Read-Only Version Library Tab displays Git Prompts + SH/SZ ComplianceRules & city parameters with zero edit/hot-reload UI", async ({
    page,
  }) => {
    await openWorkbenchAndReset(page);

    await page.getByTestId("tab-versions").click();
    const view = page.getByTestId("version-library-view");
    await expect(view).toBeVisible();
    await expect(page.getByTestId("version-library-readonly-banner")).toContainText(
      "Git 唯一真相源 · 只读检视（禁止在线热更）",
    );

    // Sub-panel 1: Git Prompt Registry
    await expect(page.getByTestId("version-library-prompts-panel")).toBeVisible();
    await expect(page.getByTestId("prompt-list-item-ticket_triage_v1")).toBeVisible();
    await expect(page.getByTestId("prompt-list-item-compliance_review_v1")).toBeVisible();

    await page.getByTestId("prompt-list-item-compliance_review_v1").click();
    await expect(page.getByTestId("version-library-prompt-viewer")).toContainText(
      "<untrusted_client_submission>",
    );

    // Strictly read-only: zero textareas, inputs, or edit/save/publish controls
    await expect(view.locator("textarea")).toHaveCount(0);
    await expect(view.locator("input")).toHaveCount(0);
    await expect(view.getByRole("button", { name: /编辑|保存|发布|热更|修改/ })).toHaveCount(0);

    // Sub-panel 2: Versioned ComplianceRules & SH/SZ City Labor Parameters
    await page.getByTestId("versions-subtab-rules").click();
    await expect(page.getByTestId("version-library-rules-panel")).toBeVisible();
    await expect(page.getByTestId("city-params-SH")).toContainText("上海市");
    await expect(page.getByTestId("city-params-SZ")).toContainText("深圳市");
    await expect(page.getByTestId("compliance-rule-row").first()).toBeVisible();

    // Jurisdiction filtering: SH only
    await page.getByTestId("rules-filter-jurisdiction-SH").click();
    await expect(page.getByTestId("compliance-rules-table")).toContainText("SH");
    await expect(page.getByTestId("compliance-rule-row").first()).toContainText("SH");

    // Jurisdiction filtering: SZ only
    await page.getByTestId("rules-filter-jurisdiction-SZ").click();
    await expect(page.getByTestId("compliance-rule-row").first()).toContainText("SZ");

    // Still strictly zero edit/save/publish/hot-reload UI
    await expect(view.locator("textarea")).toHaveCount(0);
    await expect(view.locator("input")).toHaveCount(0);
    await expect(view.getByRole("button", { name: /编辑|保存|发布|热更|修改/ })).toHaveCount(0);
  });
});
