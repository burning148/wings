import { expect, test, type Page } from "@playwright/test";

const OPERATOR_ACCOUNT = "lin.xiao@wings-hr.cn";
const OPERATOR_PASSWORD = "wings-staff-123";
const ADMIN_ACCOUNT = "admin@wings-hr.cn";
const ADMIN_PASSWORD = "wings-admin-123";

const FORBIDDEN_MODEL_SWITCH_LABELS = [
  "切换模型",
  "模型档位",
  "FAST",
  "STANDARD",
  "PRO",
  "doubao",
  "gemini",
] as const;

async function loginThroughUi(page: Page, account: string, password: string): Promise<void> {
  await page.goto("/");
  await expect(page.getByTestId("staff-login-page")).toBeVisible();
  await page.getByTestId("staff-account-input").fill(account);
  await page.getByTestId("staff-password-input").fill(password);
  await page.getByTestId("staff-login-submit").click();
}

test.describe.serial("Spec 1B-T6 Admin RBAC Center, Force Password Change, and Session Revocation", () => {
  const runSuffix = Date.now().toString(36);
  const tempEmail = `e2e.rbac.${runSuffix}@wings-hr.cn`;
  const tempDisplayName = `E2E专员-${runSuffix}`;
  const initPassword = `InitPass-${runSuffix}!`;
  const firstChangedPassword = `NewPass1-${runSuffix}!`;
  const resetTempPassword = `ResetTmp-${runSuffix}!`;
  const finalChangedPassword = `FinalPass-${runSuffix}!`;
  const customRoleCode = `E2ESiteOp_${runSuffix}`;
  const customRoleName = `站点运营E2E-${runSuffix}`;

  let createdStaffId = "";
  let firstClientId = "";
  let uncoveredTicketId = "";

  test.beforeAll(async ({ request }) => {
    const resetResp = await request.post("/api/v1/sandbox/reset");
    expect(resetResp.ok()).toBeTruthy();

    // 造一条无非全局专员覆盖的企业/站点待审单，供兜底预警提示校验
    const evtResp = await request.post("/api/v1/events/ticket-messages", {
      data: {
        event_id: `e2e-uncovered-${runSuffix}`,
        worker_code: "WK-SZ-001",
        site_code: "SZ-BAOAN-01",
        content: "4月12日宝安分拣夜班我明明干满8小时了，系统怎么显示下班缺卡、核定工时0小时？",
        occurred_at: "2026-04-15T10:15:00Z",
        execution: "sync",
      },
    });
    expect(evtResp.status()).toBe(200);
    const body = (await evtResp.json()) as { ticket_id: string };
    uncoveredTicketId = body.ticket_id;
  });

  test("1. Frontline Staff Sees Pure Workspace Without Admin Entry or Model Switcher, Blocked on /admin, and Sees Uncovered Warning", async ({
    page,
  }) => {
    await loginThroughUi(page, OPERATOR_ACCOUNT, OPERATOR_PASSWORD);

    await expect(page.getByTestId("workspace-sidebar")).toBeVisible();
    await expect(page.getByTestId("workspace-canvas")).toBeVisible();

    // 一线员工绝不渲染管理中心入口
    await expect(page.getByTestId("open-admin-btn")).toHaveCount(0);

    // 工作空间前台绝无手动切换模型或能力档位按钮
    const buttonsText = (await page.locator("button").allTextContents()).join(" ");
    for (const label of FORBIDDEN_MODEL_SWITCH_LABELS) {
      const pattern = /^[a-z]+$/i.test(label) ? new RegExp("\\b" + label + "\\b", "i") : label;
      expect(buttonsText).not.toMatch(pattern);
    }

    // 全局视野审批人可看到未覆盖企业/站点待审单兜底预警标记与详情横幅
    await expect(page.getByTestId(`uncovered-scope-badge-tkt-${uncoveredTicketId}`)).toBeVisible();
    await page.getByTestId(`thread-row-tkt-${uncoveredTicketId}`).click();
    await expect(page.getByTestId("uncovered-scope-banner")).toBeVisible();
    await expect(page.getByTestId("uncovered-scope-banner")).toContainText(/暂无|兜底|全局视野|未覆盖/);

    // 直访 /admin 安全回退至工作空间且不暴露管理内容
    await page.goto("/admin");
    await expect(page.getByTestId("admin-center")).toHaveCount(0);
    await expect(page.getByTestId("workspace-sidebar")).toBeVisible();
    await expect(page).toHaveURL(/\/$/);
    await expect(page.getByTestId("workspace-toast")).toContainText("无权访问");
  });

  test("2. SystemAdmin Lands on /admin and Operates All 4 Governance Modules End-to-End", async ({
    page,
  }) => {
    // SystemAdmin 无工作空间权限，登录后自动直达 /admin 治理中心
    await loginThroughUi(page, ADMIN_ACCOUNT, ADMIN_PASSWORD);
    await expect(page.getByTestId("admin-center")).toBeVisible();
    await expect(page).toHaveURL(/\/admin\/staff$/);
    await expect(page.getByTestId("admin-staff-panel")).toBeVisible();

    // 防锁死验证：尝试停用唯一活跃 SystemAdmin 必须被后端拒绝并清晰提示
    await page.getByTestId("admin-staff-toggle-status-STAFF-ADMIN-001").click();
    await expect(page.getByTestId("admin-status-staff-modal")).toBeVisible();
    await page.getByTestId("status-staff-submit").click();
    await expect(page.getByTestId("status-staff-error")).toBeVisible();
    await expect(page.getByTestId("status-staff-error")).toContainText(/最后|管理员|停用|锁死/);
    await page.locator('[data-testid="admin-status-staff-modal"] button:has-text("取消")').click();

    // ② 角色与功能权限配置：验证系统内置角色禁删，并创建/编辑/删除自定义角色
    await page.getByTestId("admin-nav-roles").click();
    await expect(page).toHaveURL(/\/admin\/roles$/);
    await expect(page.getByTestId("admin-roles-panel")).toBeVisible();

    for (const builtinCode of ["Operator", "SystemAdmin"]) {
      await expect(page.getByTestId(`admin-role-builtin-badge-${builtinCode}`)).toContainText("系统内置");
      await expect(page.getByTestId(`admin-role-delete-${builtinCode}`)).toBeDisabled();
    }

    await expect(page.getByTestId("admin-role-item-Operator")).toContainText("运营专员");
    await expect(page.getByTestId("admin-role-item-SystemAdmin")).toContainText("系统管理员");
    await page.getByTestId("admin-role-select-Operator").click();
    await expect(page.getByTestId("admin-perm-check-approval:risk:high")).toBeChecked();
    await expect(page.getByTestId("admin-perm-check-approval:risk:high")).toBeDisabled();

    await page.getByTestId("admin-create-role-btn").click();
    await page.getByTestId("admin-role-code-input").fill(customRoleCode);
    await page.getByTestId("admin-role-name-input").fill(customRoleName);
    await page.getByTestId("admin-role-desc-input").fill("E2E 临时自定义角色");
    await page.getByTestId("admin-perm-check-ledger:read").check();
    await page.getByTestId("admin-role-save-btn").click();
    await expect(page.getByTestId(`admin-role-item-${customRoleCode}`)).toBeVisible();

    // 编辑自定义角色名称
    await page.getByTestId(`admin-role-select-${customRoleCode}`).click();
    await page.getByTestId("admin-role-name-input").fill(`${customRoleName}-已改`);
    await page.getByTestId("admin-role-save-btn").click();
    await expect(page.getByTestId(`admin-role-item-${customRoleCode}`)).toContainText(`${customRoleName}-已改`);

    // ① 员工账号管理：新建员工（多角色 + 初始数据域），随后编辑资料
    await page.getByTestId("admin-nav-staff").click();
    await expect(page).toHaveURL(/\/admin\/staff$/);
    await page.getByTestId("admin-create-staff-btn").click();
    await expect(page.getByTestId("admin-create-staff-modal")).toBeVisible();

    await page.getByTestId("create-staff-email").fill(tempEmail);
    await page.getByTestId("create-staff-name").fill(tempDisplayName);
    await page.getByTestId("create-staff-password").fill(initPassword);
    // 分配运营专员和自定义角色
    await page.getByTestId("create-staff-role-Operator").check();
    await page.getByTestId(`create-staff-role-${customRoleCode}`).check();

    // 勾选首个 Client 级初始数据域
    const firstClientCard = page.locator('[data-testid^="create-staff-scope-client-check-"]').first();
    await expect(firstClientCard).toBeVisible();
    const clientTestId = (await firstClientCard.getAttribute("data-testid")) ?? "";
    firstClientId = clientTestId.replace("create-staff-scope-client-check-", "");
    await firstClientCard.check();

    await page.getByTestId("create-staff-reason").fill("E2E 建号验收");
    await page.getByTestId("create-staff-submit").click();
    await expect(page.getByTestId("admin-create-staff-modal")).toHaveCount(0);

    // 搜索新员工并记录 ID
    await page.getByTestId("admin-staff-search-input").fill(tempEmail);
    await page.getByTestId("admin-staff-search-btn").click();
    const newStaffRow = page.locator('[data-testid^="admin-staff-row-"]', { hasText: tempEmail });
    await expect(newStaffRow).toBeVisible();
    const rowTestId = (await newStaffRow.getAttribute("data-testid")) ?? "";
    createdStaffId = rowTestId.replace("admin-staff-row-", "");
    expect(createdStaffId.length).toBeGreaterThan(0);

    // ③ 数据域树形授权与生效权限总览：进入并校验企业级覆盖与合并权限码
    await page.getByTestId(`admin-staff-scope-${createdStaffId}`).click();
    await expect(page).toHaveURL(/\/admin\/data-scopes$/);
    await expect(page.getByTestId("admin-data-scope-panel")).toBeVisible();
    await expect(page.getByTestId(`admin-scope-tree-client-check-${firstClientId}`)).toBeChecked();
    await expect(page.getByTestId("admin-effective-permissions")).toContainText("workspace:use");
    await expect(page.getByTestId("admin-effective-permissions")).toContainText("ledger:read");
    await expect(page.getByTestId("admin-effective-scope-summary")).toContainText("企业级覆盖");

    // 切换为全局视野并保存，确认生效总览实时刷新
    await page.getByTestId("admin-scope-tree-all-toggle").check();
    await page.getByTestId("admin-scope-reason-input").fill("E2E 调整为全局视野");
    await page.getByTestId("admin-scope-save-btn").click();
    await expect(page.getByTestId("admin-effective-scope-summary")).toContainText("全局视野");

    // ④ 安全与权限审计台：按分类筛选并展开字段级 Diff
    await page.getByTestId("admin-nav-audit").click();
    await expect(page).toHaveURL(/\/admin\/audit$/);
    await expect(page.getByTestId("admin-audit-panel")).toBeVisible();
    await page.getByTestId("admin-audit-category-filter").selectOption("permission_change");
    await page.getByTestId("admin-audit-actor-type-filter").selectOption("internal_staff");
    await Promise.all([
      page.waitForResponse((response) => {
        const url = new URL(response.url());
        return response.ok() && url.pathname.endsWith("/admin/audit-events") &&
          url.searchParams.get("actor_type") === "internal_staff" &&
          url.searchParams.get("actor_id") === "STAFF-ADMIN-001";
      }),
      page.getByRole("combobox", { name: "按操作者筛选" }).selectOption("STAFF-ADMIN-001"),
    ]);

    const auditRows = page.locator('[data-testid^="admin-audit-row-"]');
    await expect(auditRows.first()).toBeVisible();
    await expect(auditRows.first()).toContainText("内部员工");
    await expect(auditRows.first()).toContainText("STAFF-ADMIN-001");
    await auditRows.first().click();

    const firstDetail = page.locator('[data-testid^="admin-audit-detail-"]').first();
    await expect(firstDetail).toBeVisible();
    await expect(page.locator('[data-testid^="admin-audit-diff-table-"]').first()).toBeVisible();

    // 顺带编辑新员工解绑自定义角色，以便后续可干净删除自定义角色
    await page.getByTestId("admin-nav-staff").click();
    await page.getByTestId("admin-staff-search-input").fill(tempEmail);
    await page.getByTestId("admin-staff-search-btn").click();
    await page.getByTestId(`admin-staff-edit-${createdStaffId}`).click();
    await page.getByTestId(`edit-staff-role-${customRoleCode}`).uncheck();
    await page.getByTestId("edit-staff-submit").click();
    await expect(page.getByTestId("admin-edit-staff-modal")).toHaveCount(0);

    await page.getByTestId("admin-nav-roles").click();
    await page.getByTestId(`admin-role-delete-${customRoleCode}`).click();
    await expect(page.getByTestId("admin-delete-role-modal")).toBeVisible();
    await page.getByTestId("admin-delete-role-confirm").click();
    await expect(page.getByTestId(`admin-role-item-${customRoleCode}`)).toHaveCount(0);
  });

  test("3. Mandatory Password Change Flow on First Login and After Admin Password Reset", async ({
    browser,
  }) => {
    const staffCtx = await browser.newContext();
    const adminCtx = await browser.newContext();
    const staffPage = await staffCtx.newPage();
    const adminPage = await adminCtx.newPage();

    try {
      // 新建员工首次登录 -> 强制进入改密界面
      await loginThroughUi(staffPage, tempEmail, initPassword);
      await expect(staffPage.getByTestId("force-change-password-page")).toBeVisible();

      // 改密前直接访问 /admin 或 / 均不可绕过，且受保护接口返回 403 password_change_required
      await staffPage.goto("/admin");
      await expect(staffPage.getByTestId("force-change-password-page")).toBeVisible();
      const blockedResp = await staffPage.request.get("/api/v1/workspace/threads");
      expect(blockedResp.status()).toBe(403);
      const blockedBody = (await blockedResp.json()) as { code?: string };
      expect(blockedBody.code).toBe("password_change_required");

      // 完成首次改密 -> 平滑进入工作空间
      await staffPage.getByTestId("current-password-input").fill(initPassword);
      await staffPage.getByTestId("new-password-input").fill(firstChangedPassword);
      await staffPage.getByTestId("confirm-password-input").fill(firstChangedPassword);
      await staffPage.getByTestId("force-change-password-submit").click();
      await expect(staffPage.getByTestId("workspace-sidebar")).toBeVisible();
      await expect(staffPage.getByTestId("staff-display-name")).toHaveText(tempDisplayName);

      // 管理员重置密码 -> 目标员工会话立即失效，重新登录再次强制改密
      await loginThroughUi(adminPage, ADMIN_ACCOUNT, ADMIN_PASSWORD);
      await expect(adminPage.getByTestId("admin-staff-panel")).toBeVisible();
      await adminPage.getByTestId("admin-staff-search-input").fill(tempEmail);
      await adminPage.getByTestId("admin-staff-search-btn").click();
      await adminPage.getByTestId(`admin-staff-reset-pwd-${createdStaffId}`).click();
      await adminPage.getByTestId("reset-pwd-input").fill(resetTempPassword);
      await adminPage.getByTestId("reset-pwd-submit").click();
      await expect(adminPage.getByTestId("admin-reset-pwd-modal")).toHaveCount(0);

      // 已登录员工触发请求 -> 401 秒级踢回登录页
      await staffPage.getByTestId("thread-search-input").fill("触发鉴权");
      await expect(staffPage.getByTestId("staff-login-page")).toBeVisible();
      await expect(staffPage.getByTestId("staff-login-notice")).toContainText(/失效|停用|重新登录/);

      // 使用临时密码重新登录 -> 再次强制改密
      await loginThroughUi(staffPage, tempEmail, resetTempPassword);
      await expect(staffPage.getByTestId("force-change-password-page")).toBeVisible();
      await staffPage.getByTestId("current-password-input").fill(resetTempPassword);
      await staffPage.getByTestId("new-password-input").fill(finalChangedPassword);
      await staffPage.getByTestId("confirm-password-input").fill(finalChangedPassword);
      await staffPage.getByTestId("force-change-password-submit").click();
      await expect(staffPage.getByTestId("workspace-sidebar")).toBeVisible();

      // 管理员停用该已登录员工 -> 员工下一次操作立即 401 踢回登录页
      await adminPage.getByTestId(`admin-staff-toggle-status-${createdStaffId}`).click();
      await expect(adminPage.getByTestId("admin-status-staff-modal")).toBeVisible();
      await adminPage.getByTestId("status-staff-reason").fill("E2E 验证停用秒级踢下线");
      await adminPage.getByTestId("status-staff-submit").click();
      await expect(adminPage.getByTestId(`admin-staff-status-badge-${createdStaffId}`)).toHaveText("已停用");

      await staffPage.getByTestId("thread-search-input").fill("停用后触发");
      await expect(staffPage.getByTestId("staff-login-page")).toBeVisible();
      await expect(staffPage.getByTestId("staff-login-notice")).toContainText(/失效|停用|重新登录/);
    } finally {
      await staffCtx.close();
      await adminCtx.close();
    }
  });
});

test("数据域面板忽略已切走员工的慢响应", async ({ page }) => {
  const slowStaffId = "STAFF-CS-001";
  const currentStaffId = "STAFF-CR-001";
  let releaseSlowResponse = () => {};
  let announceSlowStarted = () => {};
  let announceSlowFulfilled = () => {};
  const slowStarted = new Promise<void>((resolve) => {
    announceSlowStarted = resolve;
  });
  const slowFulfilled = new Promise<void>((resolve) => {
    announceSlowFulfilled = resolve;
  });
  const slowGate = new Promise<void>((resolve) => {
    releaseSlowResponse = resolve;
  });
  let savedStaffId = "";
  let savedIsAll: boolean | null = null;

  await page.route("**/api/v1/admin/staff/*/effective-access", async (route) => {
    const response = await route.fetch();
    const body = (await response.json()) as Record<string, unknown>;
    const dataScope = body.data_scope as Record<string, unknown>;
    const requestUrl = route.request().url();
    if (requestUrl.includes(`/${slowStaffId}/`)) {
      body.display_name = "慢响应员工甲";
      dataScope.is_all = true;
      announceSlowStarted();
      await slowGate;
      await route.fulfill({ response, json: body });
      announceSlowFulfilled();
      return;
    }
    if (requestUrl.includes(`/${currentStaffId}/`)) {
      body.display_name = "当前员工乙";
      dataScope.is_all = false;
      dataScope.client_ids = [];
      dataScope.site_ids = [];
    }
    await route.fulfill({ response, json: body });
  });
  await page.route("**/api/v1/admin/staff/*/data-scope", async (route) => {
    const payload = route.request().postDataJSON() as { is_all: boolean };
    savedStaffId = new URL(route.request().url()).pathname.split("/").at(-2) ?? "";
    savedIsAll = payload.is_all;
    await route.fulfill({
      status: 200,
      json: {
        staff_id: savedStaffId,
        data_scope: payload,
        updated_at: new Date().toISOString(),
      },
    });
  });

  try {
    await loginThroughUi(page, ADMIN_ACCOUNT, ADMIN_PASSWORD);
    await page.getByTestId("admin-nav-data-scopes").click();
    await page.getByTestId(`admin-scope-select-${slowStaffId}`).click();
    await slowStarted;

    await page.getByTestId(`admin-scope-select-${currentStaffId}`).click();
    await expect(page.getByTestId("admin-data-scope-panel")).toContainText("当前员工乙");
    await expect(page.getByTestId("admin-scope-save-btn")).toBeEnabled();

    releaseSlowResponse();
    await slowFulfilled;
    // 等待浏览器处理完已放行的旧响应，再确认当前员工未被覆盖。
    await page.waitForTimeout(100);

    await expect(page.getByTestId("admin-data-scope-panel")).toContainText("当前员工乙");
    await expect(page.getByTestId("admin-data-scope-panel")).not.toContainText(
      "慢响应员工甲",
    );
    await expect(page.getByTestId("admin-scope-save-btn")).toBeEnabled();
    await expect(page.getByTestId("admin-scope-tree-all-toggle")).not.toBeChecked();

    await page.getByTestId("admin-scope-save-btn").click();
    await expect.poll(() => savedStaffId).toBe(currentStaffId);
    expect(savedIsAll).toBe(false);
    await expect(page.getByTestId("admin-scope-save-btn")).toBeEnabled();
  } finally {
    releaseSlowResponse();
    await page.unroute("**/api/v1/admin/staff/*/effective-access");
    await page.unroute("**/api/v1/admin/staff/*/data-scope");
  }
});
