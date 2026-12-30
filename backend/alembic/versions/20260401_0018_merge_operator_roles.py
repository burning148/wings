"""合并旧内置一线角色并迁移统一待办的归属。

Revision ID: 20260401_0018
Revises: 20260401_0017
"""

from __future__ import annotations

from alembic import op

revision: str = "20260401_0018"
down_revision: str = "20260401_0017"


def _drop_queue_constraints() -> None:
    op.drop_constraint("ck_approval_requests_assigned_role", "approval_requests", schema="public")
    op.drop_constraint("ck_work_threads_assigned_role", "work_threads", schema="public")
    op.drop_constraint("ck_work_threads_status", "work_threads", schema="public")


def _create_queue_constraints(*, legacy: bool) -> None:
    roles = "('CaseSpecialist', 'ComplianceReviewer')" if legacy else "('Operator')"
    statuses = "'pending', 'resolved', 'auto_closed', 'human_takeover', 'chatting'"
    if legacy:
        statuses += ", 'escalated'"
    op.create_check_constraint(
        "ck_approval_requests_assigned_role",
        "approval_requests",
        f"assigned_role IN {roles}",
        schema="public",
    )
    op.create_check_constraint(
        "ck_work_threads_assigned_role",
        "work_threads",
        f"assigned_role IS NULL OR assigned_role IN {roles}",
        schema="public",
    )
    op.create_check_constraint(
        "ck_work_threads_status",
        "work_threads",
        f"status IN ({statuses})",
        schema="public",
    )


def upgrade() -> None:
    _drop_queue_constraints()

    # 已自定义同名角色时保留其权限与员工关联，使用独立编码释放内置角色名称。
    op.execute("""
        DO $$
        DECLARE
            next_code text := 'Operator_Legacy';
            suffix integer := 0;
        BEGIN
            IF EXISTS (SELECT 1 FROM public.roles WHERE code = 'Operator') THEN
                WHILE EXISTS (SELECT 1 FROM public.roles WHERE code = next_code) LOOP
                    suffix := suffix + 1;
                    next_code := 'Operator_Legacy_' || suffix;
                END LOOP;
                UPDATE public.roles SET code = next_code WHERE code = 'Operator';
                UPDATE public.staff_accounts SET role = next_code WHERE role = 'Operator';
            END IF;
        END
        $$
        """)
    op.execute("""
        INSERT INTO public.roles (id, code, name, description, is_builtin, created_at, updated_at)
        VALUES ('ROLE-OPERATOR', 'Operator', '运营专员',
                '在授权数据域内处理服务工单、合规预审和业务审批。', true, now(), now())
        """)
    op.execute("""
        INSERT INTO public.role_permissions (role_id, permission_code, created_at)
        SELECT 'ROLE-OPERATOR', code, now()
        FROM public.permissions
        WHERE code IN (
            'workspace:use', 'ledger:read', 'approval:ticket:standard',
            'approval:risk:high', 'work_item:reopen_amend', 'approval:ledger:write',
            'compliance_rule:publish', 'attachment:view_original'
        )
        """)
    op.execute("""
        INSERT INTO public.staff_roles (staff_id, role_id, created_at)
        SELECT grants.staff_id, 'ROLE-OPERATOR', min(grants.created_at)
        FROM (
            SELECT sr.staff_id, sr.created_at
            FROM public.staff_roles sr
            JOIN public.roles r ON r.id = sr.role_id
            WHERE r.is_builtin AND r.code IN ('CaseSpecialist', 'ComplianceReviewer')
            UNION ALL
            SELECT id, created_at FROM public.staff_accounts
            WHERE role IN ('CaseSpecialist', 'ComplianceReviewer')
        ) AS grants
        GROUP BY grants.staff_id
        """)
    op.execute("""
        UPDATE public.staff_accounts SET role = 'Operator'
        WHERE role IN ('CaseSpecialist', 'ComplianceReviewer')
        """)
    op.execute("""
        UPDATE public.approval_requests SET assigned_role = 'Operator'
        WHERE assigned_role IN ('CaseSpecialist', 'ComplianceReviewer')
        """)
    op.execute("""
        UPDATE public.approval_requests SET decided_by_role = 'Operator'
        WHERE decided_by_role IN ('CaseSpecialist', 'ComplianceReviewer')
        """)
    op.execute("""
        UPDATE public.approval_requests SET required_permission = 'approval:risk:high'
        WHERE risk_level = 'high' AND required_permission = 'approval:ticket:standard'
        """)
    op.execute("""
        UPDATE public.work_threads SET assigned_role = 'Operator'
        WHERE assigned_role IN ('CaseSpecialist', 'ComplianceReviewer')
        """)
    op.execute("UPDATE public.work_threads SET status = 'pending' WHERE status = 'escalated'")
    op.execute("""
        DELETE FROM public.roles
        WHERE is_builtin AND code IN ('CaseSpecialist', 'ComplianceReviewer')
        """)
    op.execute("""
        UPDATE public.permissions SET description = '审批低/中风险人工审批单与常规业务确认。'
        WHERE code = 'approval:ticket:standard'
        """)
    op.execute("""
        UPDATE public.permissions SET description = '审批高风险劳资投诉与合规拦截放行。'
        WHERE code = 'approval:risk:high'
        """)
    _create_queue_constraints(legacy=False)


def downgrade() -> None:
    _drop_queue_constraints()
    op.execute("""
        INSERT INTO public.roles (id, code, name, description, is_builtin, created_at, updated_at)
        VALUES
            ('ROLE-CASE-SPECIALIST', 'CaseSpecialist', '处置专员',
             '一线运营与客服人员，负责授权范围内的工作空间查证与常规工单审批。',
             true, now(), now()),
            ('ROLE-COMPLIANCE-REVIEWER', 'ComplianceReviewer', '风控审核员',
             '平台风控与法务人员，负责高危劳资投诉、合规拦截审批与重开更正。', true, now(), now())
        """)
    op.execute("""
        INSERT INTO public.role_permissions (role_id, permission_code, created_at)
        SELECT 'ROLE-COMPLIANCE-REVIEWER', permission_code, created_at
        FROM public.role_permissions WHERE role_id = 'ROLE-OPERATOR'
        """)
    op.execute("""
        INSERT INTO public.role_permissions (role_id, permission_code, created_at)
        SELECT 'ROLE-CASE-SPECIALIST', code, now() FROM public.permissions
        WHERE code IN ('workspace:use', 'ledger:read', 'approval:ticket:standard')
        """)
    # 合并后无法推断原岗位，回退时保留运营专员的有效业务权限。
    op.execute("""
        INSERT INTO public.staff_roles (staff_id, role_id, created_at)
        SELECT staff_id, 'ROLE-COMPLIANCE-REVIEWER', created_at
        FROM public.staff_roles WHERE role_id = 'ROLE-OPERATOR'
        """)
    op.execute("""
        UPDATE public.staff_accounts SET role = 'ComplianceReviewer' WHERE role = 'Operator'
        """)
    op.execute("""
        UPDATE public.approval_requests
        SET assigned_role = CASE WHEN required_permission = 'approval:ticket:standard'
            THEN 'CaseSpecialist' ELSE 'ComplianceReviewer' END
        WHERE assigned_role = 'Operator'
        """)
    op.execute("""
        UPDATE public.approval_requests SET decided_by_role = 'ComplianceReviewer'
        WHERE decided_by_role = 'Operator'
        """)
    op.execute("""
        UPDATE public.work_threads
        SET assigned_role = CASE WHEN risk_level = 'high'
            THEN 'ComplianceReviewer' ELSE 'CaseSpecialist' END
        WHERE assigned_role = 'Operator'
        """)
    op.execute("DELETE FROM public.roles WHERE code = 'Operator'")
    _create_queue_constraints(legacy=True)
