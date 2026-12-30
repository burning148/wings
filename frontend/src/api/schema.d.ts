/**
 * This file was auto-generated from src/api/openapi.json.
 * Do not edit manually. Run: npm run api:generate
 */

export interface paths {
    "/api/v1/admin/audit-events": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** 按 4 类高敏事件、操作者、目标实体与时间范围分页检索安全审计台（需 admin:audit:read） */
        get: operations["listAdminSecurityAuditEvents"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/admin/org-tree": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** 获取只读 Client -> Site 组织目录树（需 admin:data_scope:manage） */
        get: operations["getAdminOrgTree"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/admin/permissions": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** 查询系统标准功能权限点（Permission）字典（需 admin:role:manage） */
        get: operations["listAdminPermissions"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/admin/roles": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** 查询所有内置与自定义权限角色（Role）列表（需 admin:role:manage） */
        get: operations["listAdminRoles"];
        put?: never;
        /** 创建自定义权限角色（Role）并配置权限包（需 admin:role:manage） */
        post: operations["createAdminRole"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/admin/roles/{role_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        post?: never;
        /** 删除未被绑定的自定义权限角色，内置角色禁删（需 admin:role:manage） */
        delete: operations["deleteAdminRole"];
        options?: never;
        head?: never;
        /** 编辑权限角色资料与权限包，保护内置编码与核心治理权限（需 admin:role:manage） */
        patch: operations["updateAdminRole"];
        trace?: never;
    };
    "/api/v1/admin/staff": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** 分页搜索员工账号（StaffAccount）列表（需 admin:staff:manage） */
        get: operations["listAdminStaff"];
        put?: never;
        /** 新建员工账号（强制首登改密、多角色与初始数据域）（需 admin:staff:manage） */
        post: operations["createAdminStaff"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/admin/staff/{staff_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** 查询指定员工账号（StaffAccount）详情（需 admin:staff:manage） */
        get: operations["getAdminStaff"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        /** 编辑员工资料与多角色分配，保护最后一名活跃系统管理员（需 admin:staff:manage） */
        patch: operations["updateAdminStaff"];
        trace?: never;
    };
    "/api/v1/admin/staff/{staff_id}/data-scope": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        /** 更新指定员工的三级数据域树形授权（需 admin:data_scope:manage） */
        put: operations["updateAdminStaffDataScope"];
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/admin/staff/{staff_id}/effective-access": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** 聚合查询员工生效角色、合并权限码与生效数据域总览（需 admin:data_scope:manage 或 admin:staff:manage） */
        get: operations["getAdminStaffEffectiveAccess"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/admin/staff/{staff_id}/reset-password": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** 重置员工密码（强制改密 + 递增 auth_version 秒级踢下线）（需 admin:staff:manage） */
        post: operations["resetAdminStaffPassword"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/admin/staff/{staff_id}/status": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** 停用或启用员工账号（不物理删除，停用秒级踢下线）（需 admin:staff:manage） */
        post: operations["setAdminStaffStatus"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/ag-ui/runs": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Stream Ag Ui Run */
        post: operations["streamAgUiRun"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/approvals/{approval_id}/actions": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Execute synchronous HITL approval action (approve/edit_and_approve/reject_and_takeover) */
        post: operations["executeApprovalAction"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/auth/change-password": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Change password for the authenticated StaffAccount and reissue session cookie */
        post: operations["changeStaffPassword"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/auth/login": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Authenticate a StaffAccount by email/phone + password and issue HttpOnly session cookie */
        post: operations["loginStaffAccount"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/auth/logout": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Clear StaffAccount session cookie */
        post: operations["logoutStaffAccount"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/auth/me": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Return the currently authenticated StaffAccount or 401 */
        get: operations["getCurrentStaffAccount"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/entities/{entity_type}/{entity_id}/reopen-amend": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Append-Only Reopen & Amend a closed entity into human_takeover with amending OutboundMessage */
        post: operations["reopenAndAmendEntity"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/entities/{entity_type}/{entity_id}/takeover-reply": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Submit human-authored OutboundMessage for a human_takeover entity and resolve it */
        post: operations["submitHumanTakeoverReply"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/events/compliance-reviews": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Ingest Compliance Review Event */
        post: operations["ingestComplianceReviewEvent"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/events/ticket-messages": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Ingest Ticket Message Event */
        post: operations["ingestTicketMessageEvent"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/sandbox/reset": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Reset Sandbox */
        post: operations["resetSandbox"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/sandbox/scenarios": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List all 10 preset Demo Sandbox scenarios single-sourced from backend seed */
        get: operations["listSandboxScenarios"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/system/info": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** System Info */
        get: operations["getSystemInfo"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workspace/copilot/{thread_id}/messages": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Send a read-only lookup or ad-hoc compliance check message in Copilot */
        post: operations["sendCopilotMessage"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workspace/copilot/{thread_id}/messages/stream": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Stream real-time progress, reply deltas, and final WorkThreadDetail via SSE */
        post: operations["streamCopilotMessage"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workspace/threads": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List role-scoped pending and recent WorkThreads for the authenticated staff */
        get: operations["listWorkspaceThreads"];
        put?: never;
        /** Create an empty Copilot WorkThread owned by the authenticated staff */
        post: operations["createCopilotThread"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workspace/threads/messages/stream": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Atomically create a Copilot WorkThread from the first message and stream SSE */
        post: operations["streamNewWorkspaceThreadMessage"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workspace/threads/{thread_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Get unified WorkThreadDetail with clean evidence, messages, and draft */
        get: operations["getWorkspaceThreadDetail"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workspace/threads/{thread_id}/confirm": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Confirm pending WorkThread draft (with optional inline edits) via HITL service */
        post: operations["confirmWorkspaceThreadDraft"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workspace/threads/{thread_id}/confirm-action/{confirm_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** 处理工作会话拟议动作确认卡 */
        post: operations["confirmWorkspaceThreadAction"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workspace/threads/{thread_id}/messages": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Send natural-language chat-as-action command on Ticket or ComplianceReview thread */
        post: operations["sendWorkspaceThreadMessage"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workspace/threads/{thread_id}/messages/stream": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Stream progress, reply deltas, and final WorkThreadDetail for thread commands */
        post: operations["streamWorkspaceThreadMessage"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workspace/threads/{thread_id}/run/stop": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Explicitly stop an active background run and persist partial reply with stopped trace */
        post: operations["stopWorkspaceThreadRun"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workspace/threads/{thread_id}/run/stream": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Reconnect to a background run with Last-Event-ID or after_seq resume, or receive terminal done frame within retention window */
        get: operations["reconnectWorkspaceThreadRunStream"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workspace/threads/{thread_id}/stream": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Stream human-readable progress events and final WorkThreadDetail via SSE */
        get: operations["streamWorkspaceThreadProgress"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/workspace/threads/{thread_id}/view-state": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        /** Update staff-scoped view state (rename, pin, archive, soft-delete/undo) */
        patch: operations["updateWorkspaceThreadViewState"];
        trace?: never;
    };
    "/healthz": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Healthz */
        get: operations["getHealthz"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/readyz": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Readyz */
        get: operations["getReadyz"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
}
export type webhooks = Record<string, never>;
export interface components {
    schemas: {
        /**
         * ActionProposalPayload
         * @description 等待人工审批的待执行受控写操作载荷（拟议动作 / `ActionProposal`）。
         */
        ActionProposalPayload: {
            /** Action Type */
            action_type: string;
            /** Arguments */
            arguments?: {
                [key: string]: unknown;
            };
            /**
             * Continue Reasoning After Approval
             * @default false
             */
            continue_reasoning_after_approval: boolean;
            /** Description */
            description: string;
            /**
             * Editable Fields
             * @default []
             */
            editable_fields: string[];
            /**
             * High Impact Flags
             * @default []
             */
            high_impact_flags: string[];
            /** Idempotency Key */
            idempotency_key: string;
            precondition_snapshot?: components["schemas"]["PreconditionSnapshot"] | null;
            /** Preview */
            preview?: {
                [key: string]: unknown;
            };
            /** Proposal Id */
            proposal_id: string;
            /** Required Permission */
            required_permission?: string | null;
            required_role: components["schemas"]["ActorRole"];
            /** Title */
            title: string;
            /** Tool Name */
            tool_name: string;
        };
        /**
         * ActorRole
         * @description 限定人工审批权限边界的内部工作台操作员岗位角色。
         * @enum {string}
         */
        ActorRole: "Operator" | "SystemAdmin";
        /**
         * ActorType
         * @description 人工审批单与审计事件记录的主体类型。
         * @enum {string}
         */
        ActorType: "internal_staff" | "system_pipeline" | "external_worker" | "external_client";
        /**
         * AgUiRunRequest
         * @description 通过 AG-UI SSE 驱动延迟执行的服务工单或合规预审单轮次的请求载荷。
         */
        AgUiRunRequest: {
            /** Entity Id */
            entity_id: string;
            /**
             * Entity Type
             * @default Ticket
             * @enum {string}
             */
            entity_type: "Ticket" | "ComplianceReview";
            /** Thread Id */
            thread_id?: string | null;
            /** Turn No */
            turn_no: number;
        };
        /**
         * ApprovalAction
         * @description 操作员针对待审人工审批单（ApprovalRequest）执行的审批动作。
         * @enum {string}
         */
        ApprovalAction: "approve" | "edit_and_approve" | "reject_and_takeover";
        /**
         * ApprovalActionRequest
         * @description 覆盖全部 4 种同步 HITL 审批动作的统一请求载荷。
         */
        ApprovalActionRequest: {
            action: components["schemas"]["ApprovalAction"];
            /** Action Edits */
            action_edits?: {
                [key: string]: {
                    [key: string]: unknown;
                };
            };
            /**
             * Decision Note
             * @description 审批说明或驳回原因。
             */
            decision_note?: string | null;
            /**
             * Finalize Takeover
             * @description When True on reject_and_takeover with proposed_reply, immediately finalize.
             * @default false
             */
            finalize_takeover: boolean;
            /**
             * Proposed Reply
             * @description Required for edit_and_approve; optional final reply for reject_and_takeover.
             */
            proposed_reply?: string | null;
            /**
             * Reconcile Action
             * @description Optional edited structured reconciliation suggestion.
             */
            reconcile_action?: {
                [key: string]: unknown;
            } | null;
            /**
             * Rewrite Suggestions
             * @description Optional edited rewrite suggestions (ComplianceReview edit_and_approve).
             */
            rewrite_suggestions?: string[] | null;
            /** @description 审批改参时提交的风险等级。 */
            risk_level?: components["schemas"]["RiskLevel"] | null;
            /** @description Optional edited ComplianceVerdict (ComplianceReview edit_and_approve). */
            verdict?: components["schemas"]["ComplianceVerdict"] | null;
        };
        /**
         * ApprovalActionResponse
         * @description 执行 4 种 HITL 审批动作之一后的同步返回结果。
         */
        ApprovalActionResponse: {
            action: components["schemas"]["ApprovalAction"];
            /** Aht Seconds */
            aht_seconds: number;
            /** Approval Id */
            approval_id: string;
            approval_status: components["schemas"]["ApprovalStatus"];
            assigned_role: components["schemas"]["ActorRole"];
            /** Audit Event Id */
            audit_event_id: string;
            /** Decided At */
            decided_at?: string | null;
            decided_by_role?: components["schemas"]["ActorRole"] | null;
            /** Decided By Staff Id */
            decided_by_staff_id: string | null;
            /** Decision Note */
            decision_note?: string | null;
            edit_diff?: components["schemas"]["EditDiffResult"] | null;
            /** Entity Id */
            entity_id: string;
            /** Entity Status */
            entity_status: string;
            /** Entity Type */
            entity_type: string;
            /** High Signal Tag */
            high_signal_tag?: string | null;
            /** Initiated By Actor Id */
            initiated_by_actor_id: string | null;
            initiated_by_actor_type: components["schemas"]["ActorType"];
            /** Outbound Ai Label */
            outbound_ai_label?: string | null;
            /** Outbound Content */
            outbound_content?: string | null;
            /** Outbound Message Id */
            outbound_message_id?: string | null;
            outbound_origin?: components["schemas"]["OutboundOrigin"] | null;
            /**
             * Pii Redacted In Outbound
             * @default false
             */
            pii_redacted_in_outbound: boolean;
            risk_level: components["schemas"]["RiskLevel"];
            /** Turn No */
            turn_no: number;
        };
        /**
         * ApprovalStatus
         * @description 人工审批单（ApprovalRequest）的生命周期状态。
         * @enum {string}
         */
        ApprovalStatus: "pending" | "approved" | "edited_approved" | "rejected_takeover";
        /**
         * ComplianceReviewEventRequest
         * @description 接入 B 端用工企业合规预审单请求的标准事件载荷。
         */
        ComplianceReviewEventRequest: {
            /** Client Code */
            client_code: string;
            /** Event Id */
            event_id: string;
            /**
             * Execution
             * @default sync
             * @enum {string}
             */
            execution: "sync" | "deferred";
            /** Occurred At */
            occurred_at?: string | null;
            /** Previous Review Id */
            previous_review_id?: string | null;
            review_type: components["schemas"]["ComplianceReviewType"];
            /** Settlement Batch Code */
            settlement_batch_code?: string | null;
            /** Site Code */
            site_code?: string | null;
            /** Target Text */
            target_text?: string | null;
        };
        /**
         * ComplianceReviewEventResponse
         * @description 同步（200 OK）与异步延迟（202 Accepted）预审接入的统一响应。
         */
        ComplianceReviewEventResponse: {
            /** Approval Request Id */
            approval_request_id?: string | null;
            assigned_role?: components["schemas"]["ActorRole"] | null;
            /** Disposition Plan Id */
            disposition_plan_id?: string | null;
            /** Due At */
            due_at?: string | null;
            /** Entity Id */
            entity_id: string;
            /**
             * Entity Type
             * @default ComplianceReview
             * @constant
             */
            entity_type: "ComplianceReview";
            /** Event Id */
            event_id: string;
            /** Evidence Citations */
            evidence_citations?: components["schemas"]["EvidenceCitation"][];
            /**
             * Execution
             * @enum {string}
             */
            execution: "sync" | "deferred";
            /** Guardrail Reasons */
            guardrail_reasons: string[];
            /**
             * Idempotent Replay
             * @default false
             */
            idempotent_replay: boolean;
            /** Outbound Content */
            outbound_content?: string | null;
            /** Outbound Message Id */
            outbound_message_id?: string | null;
            outbound_origin?: components["schemas"]["OutboundOrigin"] | null;
            prescreen_risk_level: components["schemas"]["RiskLevel"];
            /** Previous Review Id */
            previous_review_id?: string | null;
            /** Previous Violation Checks */
            previous_violation_checks?: components["schemas"]["PreviousViolationCheck"][];
            /** Prompt Version */
            prompt_version?: string | null;
            proposed_verdict?: components["schemas"]["ComplianceVerdict"] | null;
            /** Review Code */
            review_code: string;
            /** Review Id */
            review_id: string;
            review_type: components["schemas"]["ComplianceReviewType"];
            risk_level: components["schemas"]["RiskLevel"];
            /** Rule Set Version */
            rule_set_version?: string | null;
            status: components["schemas"]["ComplianceReviewStatus"];
            /** Thread Id */
            thread_id: string;
            /** Trace Id */
            trace_id?: string | null;
            /**
             * Turn No
             * @default 1
             */
            turn_no: number;
            verdict?: components["schemas"]["ComplianceVerdict"] | null;
            /** Violations */
            violations?: components["schemas"]["ComplianceViolation"][];
        };
        /**
         * ComplianceReviewStatus
         * @description 用工企业（Client）合规预审单（ComplianceReview）的生命周期状态。
         * @enum {string}
         */
        ComplianceReviewStatus: "processing" | "pending_approval" | "completed" | "human_takeover";
        /**
         * ComplianceReviewType
         * @description B 端用工企业（Client）合规预审单（ComplianceReview）的提交类别。
         * @enum {string}
         */
        ComplianceReviewType: "job_posting" | "management_script" | "settlement_batch";
        /**
         * ComplianceVerdict
         * @description 合规预审单（ComplianceReview）的合规评估裁决结果。
         * @enum {string}
         */
        ComplianceVerdict: "pass" | "pass_with_edits" | "block";
        /**
         * ComplianceViolation
         * @description 面向合规预审单（ComplianceReview）的结构化违规条目与改写建议。
         */
        ComplianceViolation: {
            /** Excerpt */
            excerpt: string;
            /** Reason */
            reason: string;
            /** Rewrite Suggestion */
            rewrite_suggestion: string;
            /** Rule Ref */
            rule_ref: string;
            severity: components["schemas"]["RiskLevel"];
        };
        /**
         * ConfirmWorkThreadRequest
         * @description 待确认工作会话（WorkThread）上单一主操作按钮的确认载荷。
         */
        ConfirmWorkThreadRequest: {
            /** Action Edits */
            action_edits?: {
                [key: string]: {
                    [key: string]: unknown;
                };
            };
            /** Decision Note */
            decision_note?: string | null;
            /** Edited Content */
            edited_content?: string | null;
        };
        /**
         * CopilotDiffItem
         * @description 即席合规预审的前后合规改写对比行。
         */
        CopilotDiffItem: {
            /** Original */
            original: string;
            /** Reason */
            reason: string;
            /** Rewritten */
            rewritten: string;
        };
        /**
         * CopilotDraftPayload
         * @description 可复制和编辑的即席合规改写卡片（零数据库写副作用）。
         */
        CopilotDraftPayload: {
            /** Diffs */
            diffs?: components["schemas"]["CopilotDiffItem"][];
            /** Guardrail Note */
            guardrail_note: string;
            /** Rewritten Text */
            rewritten_text: string;
            risk_level: components["schemas"]["RiskLevel"];
            /** Title */
            title: string;
            /**
             * Verdict
             * @enum {string}
             */
            verdict: "pass" | "pass_with_edits" | "block";
            /** Verdict Label */
            verdict_label: string;
        };
        /**
         * CopilotMessageRequest
         * @description 在 Copilot 工作会话（WorkThread）中提交的用户消息。
         */
        CopilotMessageRequest: {
            /** Content */
            content: string;
        };
        /**
         * CopilotMessageResponse
         * @description 更新后的 WorkThreadDetail 及可选的可复制即席合规草稿。
         */
        CopilotMessageResponse: {
            copilot_draft?: components["schemas"]["CopilotDraftPayload"] | null;
            thread: components["schemas"]["WorkThreadDetail"];
        };
        /**
         * CreateRoleRequest
         * @description 创建自定义权限角色（Role）请求载荷。
         */
        CreateRoleRequest: {
            /** Code */
            code: string;
            /**
             * Description
             * @default
             */
            description: string;
            /** Name */
            name: string;
            /** Permission Codes */
            permission_codes?: string[];
            /** Reason */
            reason?: string | null;
        };
        /**
         * CreateStaffAccountRequest
         * @description 新建员工账号（StaffAccount）请求载荷。
         */
        CreateStaffAccountRequest: {
            data_scope?: components["schemas"]["DataScopePayload"] | null;
            /** Display Name */
            display_name: string;
            /** Email */
            email: string;
            /** Initial Password */
            initial_password: string;
            /** Phone */
            phone?: string | null;
            /** Reason */
            reason?: string | null;
            /** Role Codes */
            role_codes: string[];
        };
        /**
         * CreateWorkThreadRequest
         * @description 创建新 Copilot 工作会话（WorkThread）的可选请求载荷。
         */
        CreateWorkThreadRequest: {
            /** Title */
            title?: string | null;
        };
        /**
         * DataScopePayload
         * @description 员工账号级数据域范围（DataScope）配置载荷。
         */
        DataScopePayload: {
            /** Client Ids */
            client_ids?: string[];
            /**
             * Is All
             * @default false
             */
            is_all: boolean;
            /** Site Ids */
            site_ids?: string[];
        };
        /**
         * DataScopeSummaryResponse
         * @description 员工账号级数据域范围（DataScope）摘要。
         */
        DataScopeSummaryResponse: {
            /** Client Ids */
            client_ids: string[];
            /** Is All */
            is_all: boolean;
            /** Site Ids */
            site_ids: string[];
        };
        /**
         * EditDiffResult
         * @description AI 原始拟议处置方案（DispositionPlan）草稿与人工最终输出之间的结构化差异。
         */
        EditDiffResult: {
            /** Changed Fields */
            changed_fields?: string[];
            /** Char Delta */
            char_delta: number;
            /** Edit Ratio */
            edit_ratio: number;
            /** Field Diffs */
            field_diffs?: {
                [key: string]: {
                    [key: string]: unknown;
                };
            };
            /** Final Reply */
            final_reply: string;
            /** Is Substantial Edit */
            is_substantial_edit: boolean;
            /** Original Reply */
            original_reply: string;
            /** Similarity Ratio */
            similarity_ratio: number;
            /** Unified Diff */
            unified_diff?: string[];
        };
        /**
         * EffectiveClientSummary
         * @description 生效权限总览中的已覆盖用工企业（Client）摘要。
         */
        EffectiveClientSummary: {
            /** Client Code */
            client_code: string;
            /** Id */
            id: string;
            /** Name */
            name: string;
        };
        /**
         * EffectiveRoleDetail
         * @description 生效权限总览中的单个角色及其贡献权限码明细。
         */
        EffectiveRoleDetail: {
            /** Code */
            code: string;
            /** Id */
            id: string;
            /** Is Builtin */
            is_builtin: boolean;
            /** Name */
            name: string;
            /** Permission Codes */
            permission_codes: string[];
        };
        /**
         * EffectiveSiteSummary
         * @description 生效权限总览中的已覆盖用工站点（Site）摘要（含企业级动态继承站点）。
         */
        EffectiveSiteSummary: {
            /** Client Id */
            client_id: string;
            /** Id */
            id: string;
            /** Name */
            name: string;
            /** Site Code */
            site_code: string;
        };
        /**
         * EvidenceCitation
         * @description 支撑拟议处置方案（DispositionPlan）结论的可追溯证据引证（GLOSSARY.md）。
         */
        EvidenceCitation: {
            /** Record Id */
            record_id: string;
            source_type: components["schemas"]["EvidenceSourceType"];
            /** @default verified */
            verification_status: components["schemas"]["EvidenceVerificationStatus"];
            /** Verified Facts */
            verified_facts?: {
                [key: string]: string | number | boolean;
            };
        };
        /**
         * EvidenceSourceType
         * @description 支撑证据引证（EvidenceCitation）的权威业务记录来源类型。
         * @enum {string}
         */
        EvidenceSourceType: "ShiftRecord" | "PayoutItem" | "SettlementBatch" | "ClientEmployeeDirectory" | "ComplianceRule" | "LedgerAdjustment";
        /**
         * EvidenceVerificationStatus
         * @description 确定性后置护栏对证据引证（EvidenceCitation）的核验结果状态。
         * @enum {string}
         */
        EvidenceVerificationStatus: "verified" | "citation_mismatch";
        /** HTTPValidationError */
        HTTPValidationError: {
            /** Detail */
            detail?: components["schemas"]["ValidationError"][];
        };
        /**
         * HealthzResponse
         * @description 纯存活探针响应（不检查数据库或外部依赖）。
         */
        HealthzResponse: {
            /** App Env */
            app_env: string;
            /** Service */
            service: string;
            /**
             * Status
             * @constant
             */
            status: "ok";
            /** Version */
            version: string;
        };
        /**
         * LedgerTargetScope
         * @description 锁定目标所在的数据域范围。
         */
        LedgerTargetScope: {
            /** Client Id */
            client_id: string;
            /** Site Id */
            site_id?: string | null;
        };
        /**
         * OrgClientItem
         * @description 组织目录树中的用工企业（`Client`）响应项。
         */
        OrgClientItem: {
            /** City Code */
            city_code: string;
            /** City Name */
            city_name: string;
            /** Client Code */
            client_code: string;
            /** Contract Status */
            contract_status: string;
            /** Id */
            id: string;
            /** Industry */
            industry: string;
            /** Name */
            name: string;
            /** Sites */
            sites: components["schemas"]["OrgSiteItem"][];
        };
        /**
         * OrgSiteItem
         * @description 组织目录树中的用工站点（`Site`）响应项。
         */
        OrgSiteItem: {
            /** City Code */
            city_code: string;
            /** City Name */
            city_name: string;
            /** Client Id */
            client_id: string;
            /** District */
            district: string;
            /** Id */
            id: string;
            /** Name */
            name: string;
            /** Site Code */
            site_code: string;
            /** Status */
            status: string;
        };
        /**
         * OrgTreeResponse
         * @description `Client` -> `Site` 只读组织目录树响应。
         */
        OrgTreeResponse: {
            /** Clients */
            clients: components["schemas"]["OrgClientItem"][];
        };
        /**
         * OutboundOrigin
         * @description 不可变对外答复（OutboundMessage）的来源标识，用于决定强制 AI 显式标识。
         * @enum {string}
         */
        OutboundOrigin: "ai_auto" | "ai_approved" | "ai_edited_approved" | "human_takeover" | "human_amend";
        /**
         * PermissionItem
         * @description 标准原子级功能权限点（Permission）字典条目。
         */
        PermissionItem: {
            /** Category */
            category: string;
            /** Code */
            code: string;
            /** Description */
            description: string;
            /** Is Builtin */
            is_builtin: boolean;
            /** Name */
            name: string;
        };
        /**
         * PermissionListResponse
         * @description 功能权限点（Permission）字典列表响应。
         */
        PermissionListResponse: {
            /** Items */
            items: components["schemas"]["PermissionItem"][];
        };
        /**
         * PreconditionSnapshot
         * @description 预检读到的目标版本、实际数据域范围和可展示事实。
         */
        PreconditionSnapshot: {
            /** Entity Id */
            entity_id: string;
            /** Entity Type */
            entity_type: string;
            /** Expected Version */
            expected_version: number;
            /** Facts */
            facts?: {
                [key: string]: unknown;
            };
            /** Target Scopes */
            target_scopes: components["schemas"]["LedgerTargetScope"][];
            /** Worker Id */
            worker_id?: string | null;
        };
        /**
         * PreviousViolationCheck
         * @description 针对关联前序合规预审单（ComplianceReview）的逐项整改核验结果。
         */
        PreviousViolationCheck: {
            /** Note */
            note: string;
            /** Previous Excerpt */
            previous_excerpt: string;
            /** Previous Rule Ref */
            previous_rule_ref: string;
            /**
             * Status
             * @enum {string}
             */
            status: "resolved" | "unresolved" | "partially_resolved";
        };
        /**
         * ReadinessCheckResult
         * @description 单个就绪子系统的检查结果。
         */
        ReadinessCheckResult: {
            /** Detail */
            detail: string;
            /** Ok */
            ok: boolean;
        };
        /**
         * ReadyzResponse
         * @description 跨数据库、迁移状态与静态配置汇总的就绪探针载荷。
         */
        ReadyzResponse: {
            /** Checks */
            checks: {
                [key: string]: components["schemas"]["ReadinessCheckResult"];
            };
            /**
             * Status
             * @enum {string}
             */
            status: "ready" | "not_ready";
        };
        /**
         * ReopenAmendRequest
         * @description 闭环后追加更正（`Reopen & Amend`）的请求载荷。
         */
        ReopenAmendRequest: {
            /**
             * Amended Reply
             * @description Optional amending OutboundMessage text appended with origin=human_amend.
             */
            amended_reply?: string | null;
            /**
             * Amends Message Id
             * @description Optional prior OutboundMessage ID being amended; defaults to latest.
             */
            amends_message_id?: string | null;
            /**
             * Finalize After Amend
             * @description When True (and amended_reply provided), immediately return entity to resolved/completed.
             * @default false
             */
            finalize_after_amend: boolean;
            /** Reason */
            reason: string;
        };
        /**
         * ReopenAmendResponse
         * @description 追加更正（`Reopen & Amend`）操作的返回结果。
         */
        ReopenAmendResponse: {
            actor_role: components["schemas"]["ActorRole"];
            /** Amended From Message Id */
            amended_from_message_id?: string | null;
            /** Audit Event Id */
            audit_event_id: string;
            /** Entity Id */
            entity_id: string;
            /** Entity Status */
            entity_status: string;
            /** Entity Type */
            entity_type: string;
            /** High Signal Tag */
            high_signal_tag: string;
            /** Outbound Ai Label */
            outbound_ai_label?: string | null;
            /** Outbound Content */
            outbound_content?: string | null;
            /** Outbound Message Id */
            outbound_message_id?: string | null;
            outbound_origin?: components["schemas"]["OutboundOrigin"] | null;
            /**
             * Pii Redacted In Outbound
             * @default false
             */
            pii_redacted_in_outbound: boolean;
            /** Previous Status */
            previous_status: string;
            /** Reason */
            reason: string;
            /** Turn No */
            turn_no: number;
        };
        /**
         * ResetStaffPasswordRequest
         * @description 管理员重置员工密码请求载荷（强制首登改密 + 递增 auth_version）。
         */
        ResetStaffPasswordRequest: {
            /** New Password */
            new_password: string;
            /** Reason */
            reason?: string | null;
        };
        /**
         * ResolveThreadActionRequest
         * @description 提交内联拟议动作的批准、拒绝或取消。
         */
        ResolveThreadActionRequest: {
            /**
             * Action
             * @default approve
             * @enum {string}
             */
            action: "approve" | "reject" | "cancel";
            /** Decision Note */
            decision_note?: string | null;
            /** Edited Fields */
            edited_fields?: {
                [key: string]: unknown;
            };
        };
        /**
         * RiskLevel
         * @description 决定自动闭环或人工审批（HITL）路由的合规与争议严重度分级。
         * @enum {string}
         */
        RiskLevel: "low" | "medium" | "high";
        /**
         * RoleListResponse
         * @description 权限角色（Role）列表响应。
         */
        RoleListResponse: {
            /** Items */
            items: components["schemas"]["RoleSummary"][];
        };
        /**
         * RoleSummary
         * @description 权限角色（Role）详情（含绑定权限码与活跃/历史绑定账号数）。
         */
        RoleSummary: {
            /** Code */
            code: string;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /** Description */
            description: string;
            /** Id */
            id: string;
            /** Is Builtin */
            is_builtin: boolean;
            /** Name */
            name: string;
            /** Permission Codes */
            permission_codes: string[];
            /** Staff Count */
            staff_count: number;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /**
         * SandboxResetResponse
         * @description 幂等演示沙盒重置完成后返回的响应载荷。
         */
        SandboxResetResponse: {
            /**
             * Anchor Date
             * Format: date
             */
            anchor_date: string;
            /** Counts */
            counts: {
                [key: string]: number;
            };
            /** Scenario Codes */
            scenario_codes: string[];
            /** Scenario Count */
            scenario_count: number;
            /** Seed Version */
            seed_version: string;
            /**
             * Status
             * @constant
             */
            status: "reset_completed";
        };
        /**
         * SandboxScenarioItem
         * @description 面向事件模拟器只读暴露的单条预置演示沙盒场景。
         */
        SandboxScenarioItem: {
            /**
             * Api Endpoint
             * @enum {string}
             */
            api_endpoint: "/api/v1/events/ticket-messages" | "/api/v1/events/compliance-reviews";
            /**
             * Category
             * @enum {string}
             */
            category: "c_attendance_payout" | "c_high_risk_adversarial" | "b_compliance_review";
            /** Client Code */
            client_code: string;
            /** Code */
            code: string;
            /**
             * Expected Tier
             * @enum {string}
             */
            expected_tier: "L1" | "L2";
            /** Followup Payload */
            followup_payload?: string | null;
            /** Review Type */
            review_type?: ("job_posting" | "management_script" | "settlement_batch") | null;
            /** Sample Payload */
            sample_payload: string;
            /** Settlement Batch Code */
            settlement_batch_code?: string | null;
            /** Site Code */
            site_code?: string | null;
            /**
             * Stream
             * @enum {string}
             */
            stream: "ticket" | "compliance_review";
            /** Title */
            title: string;
            /** Worker Code */
            worker_code?: string | null;
        };
        /**
         * SandboxScenariosResponse
         * @description 10 条预置演示沙盒场景的只读目录。
         */
        SandboxScenariosResponse: {
            /** Items */
            items: components["schemas"]["SandboxScenarioItem"][];
            /** Seed Version */
            seed_version: string;
            /** Total */
            total: number;
        };
        /**
         * SecurityAuditEventItem
         * @description 安全与权限审计台单条高敏不可变审计事件（含脱敏字段级 Diff）。
         */
        SecurityAuditEventItem: {
            /** Actor Id */
            actor_id: string | null;
            /** Actor Role */
            actor_role: string | null;
            /** Actor Staff Id */
            actor_staff_id: string | null;
            actor_type: components["schemas"]["ActorType"];
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /** Entity Id */
            entity_id: string;
            /** Entity Type */
            entity_type: string;
            /** Event Type */
            event_type: string;
            /** Field Diff */
            field_diff: {
                [key: string]: {
                    [key: string]: unknown;
                };
            } | null;
            /** Id */
            id: string;
            /** Payload */
            payload: {
                [key: string]: unknown;
            };
            /** Security Category */
            security_category: string;
        };
        /**
         * SecurityAuditEventListResponse
         * @description 安全与权限审计台分页查询响应。
         */
        SecurityAuditEventListResponse: {
            /** Items */
            items: components["schemas"]["SecurityAuditEventItem"][];
            /** Limit */
            limit: number;
            /** Offset */
            offset: number;
            /** Total */
            total: number;
        };
        /**
         * SendThreadMessageRequest
         * @description 服务工单或合规预审单会话上的自然语言对话操作指令。
         */
        SendThreadMessageRequest: {
            /** Content */
            content: string;
        };
        /**
         * SetStaffStatusRequest
         * @description 停用或启用员工账号请求载荷（不物理删除）。
         */
        SetStaffStatusRequest: {
            /** Is Active */
            is_active: boolean;
            /** Reason */
            reason?: string | null;
        };
        /**
         * StaffAccountListResponse
         * @description 管理端员工账号分页列表响应。
         */
        StaffAccountListResponse: {
            /** Items */
            items: components["schemas"]["StaffAccountSummary"][];
            /** Limit */
            limit: number;
            /** Offset */
            offset: number;
            /** Total */
            total: number;
        };
        /**
         * StaffAccountSummary
         * @description 管理端员工账号（StaffAccount）详情与授权摘要。
         */
        StaffAccountSummary: {
            /** Auth Version */
            auth_version: number;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            data_scope: components["schemas"]["DataScopePayload"];
            /** Display Name */
            display_name: string;
            /** Email */
            email: string;
            /** Id */
            id: string;
            /** Is Active */
            is_active: boolean;
            /** Must Change Password */
            must_change_password: boolean;
            /** Phone */
            phone: string | null;
            /** Primary Role */
            primary_role: string;
            /** Roles */
            roles: string[];
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /**
         * StaffChangePasswordRequest
         * @description 已认证员工自主修改密码请求载荷。
         */
        StaffChangePasswordRequest: {
            /** Current Password */
            current_password: string;
            /** New Password */
            new_password: string;
        };
        /**
         * StaffDataScopeResponse
         * @description 员工数据域范围（DataScope）更新响应。
         */
        StaffDataScopeResponse: {
            data_scope: components["schemas"]["DataScopePayload"];
            /** Staff Id */
            staff_id: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
        };
        /**
         * StaffEffectiveAccessResponse
         * @description 聚合展示指定员工生效角色、合并权限码与生效数据域总览响应。
         */
        StaffEffectiveAccessResponse: {
            /** Auth Version */
            auth_version: number;
            data_scope: components["schemas"]["DataScopePayload"];
            /** Display Name */
            display_name: string;
            /** Effective Clients */
            effective_clients: components["schemas"]["EffectiveClientSummary"][];
            /** Effective Permissions */
            effective_permissions: string[];
            /** Effective Sites */
            effective_sites: components["schemas"]["EffectiveSiteSummary"][];
            /** Email */
            email: string;
            /** Is Active */
            is_active: boolean;
            /** Must Change Password */
            must_change_password: boolean;
            /** Roles */
            roles: components["schemas"]["EffectiveRoleDetail"][];
            /** Staff Id */
            staff_id: string;
        };
        /**
         * StaffLoginRequest
         * @description 邮箱或手机号 + 密码登录请求载荷。
         */
        StaffLoginRequest: {
            /** Account */
            account: string;
            /** Password */
            password: string;
        };
        /**
         * StaffLogoutResponse
         * @description 登出确认响应载荷。
         */
        StaffLogoutResponse: {
            /**
             * Ok
             * @default true
             */
            ok: boolean;
        };
        /**
         * StaffProfileResponse
         * @description 已认证的内部员工资料（含多角色、生效权限码、数据域摘要与强制改密标记）。
         */
        StaffProfileResponse: {
            data_scope: components["schemas"]["DataScopeSummaryResponse"];
            /** Display Name */
            display_name: string;
            /** Email */
            email: string;
            /** Id */
            id: string;
            /** Must Change Password */
            must_change_password: boolean;
            /** Permissions */
            permissions: string[];
            /** Phone */
            phone: string | null;
            /** Role */
            role: string;
            /** Roles */
            roles: string[];
        };
        /**
         * SystemInfoResponse
         * @description 已鉴权的系统运行时信息摘要。
         */
        SystemInfoResponse: {
            /** App Env */
            app_env: string;
            /** Auth Required */
            auth_required: boolean;
            /** Modules */
            modules: string[];
            /** Sandbox Reset Enabled */
            sandbox_reset_enabled: boolean;
            /** Service */
            service: string;
            /** Version */
            version: string;
        };
        /**
         * TakeoverReplyRequest
         * @description 人工撰写的答复内容，用于办结处于 `human_takeover` 状态的处置事项（WorkItem）。
         */
        TakeoverReplyRequest: {
            /**
             * Content
             * @description Human-authored formal reply body.
             */
            content: string;
            /** Decision Note */
            decision_note?: string | null;
            verdict?: components["schemas"]["ComplianceVerdict"] | null;
        };
        /**
         * TakeoverReplyResponse
         * @description 提交人工接管答复后的返回结果。
         */
        TakeoverReplyResponse: {
            actor_role: components["schemas"]["ActorRole"];
            /** Audit Event Id */
            audit_event_id: string;
            /** Entity Id */
            entity_id: string;
            /** Entity Status */
            entity_status: string;
            /** Entity Type */
            entity_type: string;
            /** Outbound Ai Label */
            outbound_ai_label: string;
            /** Outbound Content */
            outbound_content: string;
            /** Outbound Message Id */
            outbound_message_id: string;
            outbound_origin: components["schemas"]["OutboundOrigin"];
            /** Pii Redacted In Outbound */
            pii_redacted_in_outbound: boolean;
            /** Turn No */
            turn_no: number;
        };
        /**
         * ThreadViewStateResponse
         * @description 更新后的账号级会话视图状态（ThreadViewState）响应。
         */
        ThreadViewStateResponse: {
            /** Archived At */
            archived_at?: string | null;
            /** Custom Title */
            custom_title?: string | null;
            /** Deleted At */
            deleted_at?: string | null;
            /**
             * Is Archived
             * @default false
             */
            is_archived: boolean;
            /**
             * Is Deleted
             * @default false
             */
            is_deleted: boolean;
            /**
             * Is Pinned
             * @default false
             */
            is_pinned: boolean;
            /** Pinned At */
            pinned_at?: string | null;
            /** Thread Id */
            thread_id: string;
            /** Title */
            title: string;
            /**
             * Title Locked
             * @default false
             */
            title_locked: boolean;
        };
        /**
         * TicketMessageEventRequest
         * @description 接入零工服务工单消息的标准事件载荷。
         */
        TicketMessageEventRequest: {
            /** Content */
            content: string;
            /** Event Id */
            event_id: string;
            /**
             * Execution
             * @default sync
             * @enum {string}
             */
            execution: "sync" | "deferred";
            /**
             * Occurred At
             * Format: date-time
             */
            occurred_at: string;
            /** Site Code */
            site_code?: string | null;
            /** Ticket Id */
            ticket_id?: string | null;
            /** Worker Code */
            worker_code: string;
        };
        /**
         * TicketMessageEventResponse
         * @description 同步（200 OK）与异步延迟（202 Accepted）接入的统一响应。
         */
        TicketMessageEventResponse: {
            /** Approval Request Id */
            approval_request_id?: string | null;
            assigned_role?: components["schemas"]["ActorRole"] | null;
            /** Disposition Plan Id */
            disposition_plan_id?: string | null;
            /** Due At */
            due_at?: string | null;
            /** Entity Id */
            entity_id: string;
            /**
             * Entity Type
             * @default Ticket
             * @constant
             */
            entity_type: "Ticket";
            /** Event Id */
            event_id: string;
            /** Evidence Citations */
            evidence_citations?: components["schemas"]["EvidenceCitation"][];
            /**
             * Execution
             * @enum {string}
             */
            execution: "sync" | "deferred";
            /** Guardrail Reasons */
            guardrail_reasons: string[];
            /**
             * Idempotent Replay
             * @default false
             */
            idempotent_replay: boolean;
            /** Outbound Content */
            outbound_content?: string | null;
            /** Outbound Message Id */
            outbound_message_id?: string | null;
            outbound_origin?: components["schemas"]["OutboundOrigin"] | null;
            prescreen_risk_level: components["schemas"]["RiskLevel"];
            /** Prompt Version */
            prompt_version?: string | null;
            risk_level: components["schemas"]["RiskLevel"];
            /** Rule Set Version */
            rule_set_version?: string | null;
            status: components["schemas"]["TicketStatus"];
            /** Thread Id */
            thread_id: string;
            /** Ticket Id */
            ticket_id: string;
            /** Trace Id */
            trace_id?: string | null;
            /** Turn No */
            turn_no: number;
        };
        /**
         * TicketStatus
         * @description 零工（Worker）服务工单（Ticket）的生命周期状态。
         * @enum {string}
         */
        TicketStatus: "processing" | "pending_approval" | "resolved" | "human_takeover";
        /**
         * UpdateRoleRequest
         * @description 编辑权限角色（Role）与权限包请求载荷。
         */
        UpdateRoleRequest: {
            /** Code */
            code?: string | null;
            /** Description */
            description?: string | null;
            /** Name */
            name?: string | null;
            /** Permission Codes */
            permission_codes?: string[] | null;
            /** Reason */
            reason?: string | null;
        };
        /**
         * UpdateStaffAccountRequest
         * @description 编辑员工资料与多角色分配请求载荷。
         */
        UpdateStaffAccountRequest: {
            /** Display Name */
            display_name?: string | null;
            /** Phone */
            phone?: string | null;
            /** Reason */
            reason?: string | null;
            /** Role Codes */
            role_codes?: string[] | null;
            /**
             * Update Phone
             * @default false
             */
            update_phone: boolean;
        };
        /**
         * UpdateStaffDataScopeRequest
         * @description 更新指定员工三级数据域范围（DataScope）树形授权载荷。
         */
        UpdateStaffDataScopeRequest: {
            /** Client Ids */
            client_ids?: string[];
            /**
             * Is All
             * @default false
             */
            is_all: boolean;
            /** Reason */
            reason?: string | null;
            /** Site Ids */
            site_ids?: string[];
        };
        /**
         * UpdateThreadViewStateRequest
         * @description 按员工账号更新工作会话（WorkThread）个人视图状态（ThreadViewState）的请求载荷。
         */
        UpdateThreadViewStateRequest: {
            /** Archived */
            archived?: boolean | null;
            /** Custom Title */
            custom_title?: string | null;
            /** Deleted */
            deleted?: boolean | null;
            /** Pinned */
            pinned?: boolean | null;
        };
        /** ValidationError */
        ValidationError: {
            /** Context */
            ctx?: Record<string, never>;
            /** Input */
            input?: unknown;
            /** Location */
            loc: (string | number)[];
            /** Message */
            msg: string;
            /** Error Type */
            type: string;
        };
        /**
         * WorkThreadDetail
         * @description Variant A 工作空间画布使用的统一会话详情视图。
         */
        WorkThreadDetail: {
            /** Archived At */
            archived_at?: string | null;
            assigned_role?: components["schemas"]["ActorRole"] | null;
            /**
             * Category
             * @enum {string}
             */
            category: "Ticket" | "ComplianceReview" | "Copilot";
            copilot_draft?: components["schemas"]["CopilotDraftPayload"] | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            /** Custom Title */
            custom_title?: string | null;
            draft?: components["schemas"]["WorkspaceDraftView"] | null;
            /** Entity Id */
            entity_id?: string | null;
            /** Entity Type */
            entity_type?: ("Ticket" | "ComplianceReview") | null;
            /** Evidence Items */
            evidence_items?: components["schemas"]["WorkspaceEvidenceItem"][];
            /**
             * Evidence Summary
             * @default
             */
            evidence_summary: string;
            /** Id */
            id: string;
            /**
             * Is Archived
             * @default false
             */
            is_archived: boolean;
            /**
             * Is Pinned
             * @default false
             */
            is_pinned: boolean;
            /**
             * Is Running
             * @default false
             */
            is_running: boolean;
            /** Messages */
            messages?: components["schemas"]["WorkThreadMessageView"][];
            /** Owner Staff Id */
            owner_staff_id?: string | null;
            /** Pinned At */
            pinned_at?: string | null;
            /** Read Only Reason */
            read_only_reason?: string | null;
            /** Risk Label */
            risk_label: string;
            /**
             * Risk Level
             * @enum {string}
             */
            risk_level: "low" | "medium" | "high" | "neutral";
            /**
             * Run Status
             * @default idle
             * @enum {string}
             */
            run_status: "idle" | "running" | "stopping";
            /** Sent Messages */
            sent_messages?: string[];
            /** Sent Summary */
            sent_summary?: string | null;
            /**
             * Status
             * @enum {string}
             */
            status: "pending" | "resolved" | "auto_closed" | "human_takeover" | "chatting";
            /** Subtitle */
            subtitle: string;
            /** Title */
            title: string;
            /**
             * Title Locked
             * @default false
             */
            title_locked: boolean;
            /** Uncovered Scope Message */
            uncovered_scope_message?: string | null;
            /**
             * Uncovered Scope Warning
             * @default false
             */
            uncovered_scope_warning: boolean;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
            /** Updated At Label */
            updated_at_label: string;
        };
        /**
         * WorkThreadListResponse
         * @description 按角色作用域筛选的工作会话列表，支持置顶、待办、常规游标分页与检索片段。
         */
        WorkThreadListResponse: {
            /**
             * Has More
             * @default false
             */
            has_more: boolean;
            /** Next Cursor */
            next_cursor?: string | null;
            /** Pending */
            pending: components["schemas"]["WorkThreadSummary"][];
            /** Pinned */
            pinned?: components["schemas"]["WorkThreadSummary"][];
            /** Recent */
            recent: components["schemas"]["WorkThreadSummary"][];
        };
        /**
         * WorkThreadMessageView
         * @description 工作会话（WorkThread）对话流中的单条消息轮次。
         */
        WorkThreadMessageView: {
            action_confirm?: components["schemas"]["WorkspaceActionConfirm"] | null;
            /**
             * Created At
             * Format: date-time
             */
            created_at: string;
            fact_summary_card?: components["schemas"]["WorkspaceFactCard"] | null;
            /** Id */
            id: string;
            /**
             * Sender
             * @enum {string}
             */
            sender: "user" | "ai" | "incoming" | "system";
            /** Sender Name */
            sender_name: string;
            /** Text */
            text: string;
            /** Timestamp */
            timestamp: string;
            trace?: components["schemas"]["WorkThreadTrace"] | null;
        };
        /**
         * WorkThreadSummary
         * @description 侧边栏「待你确认」或「近期记录」分组下的工作会话条目。
         */
        WorkThreadSummary: {
            /** Archived At */
            archived_at?: string | null;
            assigned_role?: components["schemas"]["ActorRole"] | null;
            /**
             * Category
             * @enum {string}
             */
            category: "Ticket" | "ComplianceReview" | "Copilot";
            /** Custom Title */
            custom_title?: string | null;
            /** Entity Id */
            entity_id?: string | null;
            /** Entity Type */
            entity_type?: ("Ticket" | "ComplianceReview") | null;
            /** Id */
            id: string;
            /**
             * Is Archived
             * @default false
             */
            is_archived: boolean;
            /**
             * Is Pinned
             * @default false
             */
            is_pinned: boolean;
            /**
             * Is Running
             * @default false
             */
            is_running: boolean;
            /** Match Snippet */
            match_snippet?: string | null;
            /** Pinned At */
            pinned_at?: string | null;
            /** Risk Label */
            risk_label: string;
            /**
             * Risk Level
             * @enum {string}
             */
            risk_level: "low" | "medium" | "high" | "neutral";
            /**
             * Run Status
             * @default idle
             * @enum {string}
             */
            run_status: "idle" | "running" | "stopping";
            /**
             * Status
             * @enum {string}
             */
            status: "pending" | "resolved" | "auto_closed" | "human_takeover" | "chatting";
            /** Subtitle */
            subtitle: string;
            /** Title */
            title: string;
            /**
             * Title Locked
             * @default false
             */
            title_locked: boolean;
            /** Uncovered Scope Message */
            uncovered_scope_message?: string | null;
            /**
             * Uncovered Scope Warning
             * @default false
             */
            uncovered_scope_warning: boolean;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
            /** Updated At Label */
            updated_at_label: string;
        };
        /**
         * WorkThreadTrace
         * @description 随 AI 消息落盘并用于刷新回看的执行轨迹摘要。
         */
        WorkThreadTrace: {
            /** Duration Seconds */
            duration_seconds: number;
            /**
             * Finish Reason
             * @default completed
             * @enum {string}
             */
            finish_reason: "completed" | "stopped" | "interrupted_by_restart" | "worker_crashed";
            /** Steps */
            steps?: components["schemas"]["WorkThreadTraceStep"][];
        };
        /**
         * WorkThreadTraceStep
         * @description 持久化至消息轨迹的脱敏、业务可读执行步骤。
         */
        WorkThreadTraceStep: {
            /** Detail */
            detail?: string | null;
            /** Id */
            id: string;
            /**
             * Kind
             * @enum {string}
             */
            kind: "thinking" | "tool" | "writing";
            /** Label */
            label: string;
            /**
             * Status
             * @enum {string}
             */
            status: "running" | "done";
        };
        /**
         * WorkspaceActionConfirm
         * @description 由后端拟议动作（ActionProposal）元数据驱动的轻量内联确认卡片。
         */
        WorkspaceActionConfirm: {
            /** Confirm Label */
            confirm_label: string;
            /** Description */
            description: string;
            /** Execution Result */
            execution_result?: {
                [key: string]: unknown;
            } | null;
            /** Id */
            id: string;
            /** Kind */
            kind: string;
            proposal?: components["schemas"]["ActionProposalPayload"] | null;
            /**
             * Resolved
             * @default false
             */
            resolved: boolean;
            /** Status */
            status?: ("pending" | "approved" | "rejected" | "cancelled") | null;
            /** Success Message */
            success_message?: string | null;
            /** Title */
            title: string;
        };
        /**
         * WorkspaceDiffItem
         * @description 合规改写前后对比行。
         */
        WorkspaceDiffItem: {
            /** Original */
            original: string;
            /** Reason */
            reason: string;
            /** Rewritten */
            rewritten: string;
        };
        /**
         * WorkspaceDraftView
         * @description 等待人工显式确认的可编辑草稿卡片。
         */
        WorkspaceDraftView: {
            /** Action Proposals */
            action_proposals?: components["schemas"]["ActionProposalPayload"][];
            /** Approval Id */
            approval_id: string;
            /** Batch Metrics */
            batch_metrics?: components["schemas"]["WorkspaceFactPair"][] | null;
            /** Content */
            content: string;
            /** Diffs */
            diffs?: components["schemas"]["WorkspaceDiffItem"][] | null;
            /**
             * Edited By Human
             * @default false
             */
            edited_by_human: boolean;
            /** Guardrail Note */
            guardrail_note: string;
            /** High Impact Flags */
            high_impact_flags?: string[];
            /**
             * Kind
             * @enum {string}
             */
            kind: "outbound_reply" | "compliance_rewrite" | "settlement_block";
            /** Primary Action Label */
            primary_action_label: string;
            /** Recipient Label */
            recipient_label: string;
        };
        /**
         * WorkspaceEvidenceItem
         * @description 清晰业务可读的证据引证（零原始技术/轨迹字段）。
         */
        WorkspaceEvidenceItem: {
            /** Detail */
            detail: string;
            /** Id */
            id: string;
            /** Label */
            label: string;
            /** Title */
            title: string;
        };
        /**
         * WorkspaceFactCard
         * @description 嵌入 AI 消息中的结构化事实摘要卡片。
         */
        WorkspaceFactCard: {
            /** Items */
            items?: components["schemas"]["WorkspaceFactPair"][];
            /** Title */
            title: string;
        };
        /**
         * WorkspaceFactPair
         * @description 展示在会话事实卡片中的单个键值对。
         */
        WorkspaceFactPair: {
            /**
             * Emphasis
             * @default false
             */
            emphasis: boolean;
            /** Label */
            label: string;
            /** Value */
            value: string;
        };
        /**
         * WorkspaceThreadMutationResponse
         * @description 返回刷新后 WorkThreadDetail 的统一会话变更响应。
         */
        WorkspaceThreadMutationResponse: {
            thread: components["schemas"]["WorkThreadDetail"];
        };
    };
    responses: never;
    parameters: never;
    requestBodies: never;
    headers: never;
    pathItems: never;
}
export type $defs = Record<string, never>;
export interface operations {
    listAdminSecurityAuditEvents: {
        parameters: {
            query?: {
                category?: string | null;
                event_type?: string | null;
                actor_staff_id?: string | null;
                actor_type?: components["schemas"]["ActorType"] | null;
                actor_id?: string | null;
                target_type?: string | null;
                target_id?: string | null;
                since?: string | null;
                until?: string | null;
                limit?: number;
                offset?: number;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["SecurityAuditEventListResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    getAdminOrgTree: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["OrgTreeResponse"];
                };
            };
        };
    };
    listAdminPermissions: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["PermissionListResponse"];
                };
            };
        };
    };
    listAdminRoles: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["RoleListResponse"];
                };
            };
        };
    };
    createAdminRole: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["CreateRoleRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["RoleSummary"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    deleteAdminRole: {
        parameters: {
            query?: {
                reason?: string | null;
            };
            header?: never;
            path: {
                role_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            204: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    updateAdminRole: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                role_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["UpdateRoleRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["RoleSummary"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    listAdminStaff: {
        parameters: {
            query?: {
                q?: string | null;
                is_active?: boolean | null;
                role_code?: string | null;
                limit?: number;
                offset?: number;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["StaffAccountListResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    createAdminStaff: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["CreateStaffAccountRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["StaffAccountSummary"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    getAdminStaff: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                staff_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["StaffAccountSummary"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    updateAdminStaff: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                staff_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["UpdateStaffAccountRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["StaffAccountSummary"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    updateAdminStaffDataScope: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                staff_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["UpdateStaffDataScopeRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["StaffDataScopeResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    getAdminStaffEffectiveAccess: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                staff_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["StaffEffectiveAccessResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    resetAdminStaffPassword: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                staff_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["ResetStaffPasswordRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["StaffAccountSummary"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    setAdminStaffStatus: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                staff_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["SetStaffStatusRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["StaffAccountSummary"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    streamAgUiRun: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["AgUiRunRequest"];
            };
        };
        responses: {
            /** @description AG-UI SSE event stream with 15s keepalive heartbeats. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": unknown;
                    "text/event-stream": unknown;
                };
            };
            /** @description Entity not found. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
            /** @description Turn already claimed or executed (DB re-entry guard). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    executeApprovalAction: {
        parameters: {
            query?: never;
            header?: {
                /** @description Optional role projection for an authenticated StaffAccount; this header cannot authenticate the request */
                "X-Wings-Actor-Role"?: components["schemas"]["ActorRole"] | null;
            };
            path: {
                approval_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["ApprovalActionRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApprovalActionResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    changeStaffPassword: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["StaffChangePasswordRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["StaffProfileResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    loginStaffAccount: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["StaffLoginRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["StaffProfileResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    logoutStaffAccount: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["StaffLogoutResponse"];
                };
            };
        };
    };
    getCurrentStaffAccount: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["StaffProfileResponse"];
                };
            };
        };
    };
    reopenAndAmendEntity: {
        parameters: {
            query?: never;
            header?: {
                /** @description Optional role projection for an authenticated StaffAccount; this header cannot authenticate the request */
                "X-Wings-Actor-Role"?: components["schemas"]["ActorRole"] | null;
            };
            path: {
                entity_type: string;
                entity_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["ReopenAmendRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ReopenAmendResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    submitHumanTakeoverReply: {
        parameters: {
            query?: never;
            header?: {
                /** @description Optional role projection for an authenticated StaffAccount; this header cannot authenticate the request */
                "X-Wings-Actor-Role"?: components["schemas"]["ActorRole"] | null;
            };
            path: {
                entity_type: string;
                entity_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["TakeoverReplyRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["TakeoverReplyResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    ingestComplianceReviewEvent: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["ComplianceReviewEventRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ComplianceReviewEventResponse"];
                };
            };
            /** @description Accepted */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ComplianceReviewEventResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    ingestTicketMessageEvent: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["TicketMessageEventRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["TicketMessageEventResponse"];
                };
            };
            /** @description Accepted */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["TicketMessageEventResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    resetSandbox: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["SandboxResetResponse"];
                };
            };
        };
    };
    listSandboxScenarios: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["SandboxScenariosResponse"];
                };
            };
        };
    };
    getSystemInfo: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["SystemInfoResponse"];
                };
            };
        };
    };
    sendCopilotMessage: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                thread_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["CopilotMessageRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["CopilotMessageResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    streamCopilotMessage: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                thread_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["CopilotMessageRequest"];
            };
        };
        responses: {
            /** @description SSE stream of progress, delta, and done frames. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": unknown;
                    "text/event-stream": unknown;
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    listWorkspaceThreads: {
        parameters: {
            query?: {
                /** @description Case-insensitive pg_trgm search across titles, custom title, subtitle, and message content */
                q?: string | null;
                /** @description List view filter: active (default) or archived */
                view?: "active" | "archived";
                /** @description Base64url JSON pagination cursor ({updated_at, id}) from previous page */
                cursor?: string | null;
                /** @description Maximum number of regular threads returned per page (1-100) */
                limit?: number;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkThreadListResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    createCopilotThread: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: {
            content: {
                "application/json": components["schemas"]["CreateWorkThreadRequest"] | null;
            };
        };
        responses: {
            /** @description Successful Response */
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkThreadDetail"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    streamNewWorkspaceThreadMessage: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["SendThreadMessageRequest"];
            };
        };
        responses: {
            /** @description SSE stream starting with thread_created followed by progress, delta, and done frames. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": unknown;
                    "text/event-stream": unknown;
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    getWorkspaceThreadDetail: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                thread_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkThreadDetail"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    confirmWorkspaceThreadDraft: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                thread_id: string;
            };
            cookie?: never;
        };
        requestBody?: {
            content: {
                "application/json": components["schemas"]["ConfirmWorkThreadRequest"] | null;
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkThreadDetail"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    confirmWorkspaceThreadAction: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                thread_id: string;
                confirm_id: string;
            };
            cookie?: never;
        };
        requestBody?: {
            content: {
                "application/json": components["schemas"]["ResolveThreadActionRequest"] | null;
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkspaceThreadMutationResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    sendWorkspaceThreadMessage: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                thread_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["SendThreadMessageRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkspaceThreadMutationResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    streamWorkspaceThreadMessage: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                thread_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["SendThreadMessageRequest"];
            };
        };
        responses: {
            /** @description SSE stream of progress, delta, and done frames. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": unknown;
                    "text/event-stream": unknown;
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    stopWorkspaceThreadRun: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                thread_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkThreadDetail"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    reconnectWorkspaceThreadRunStream: {
        parameters: {
            query?: {
                /** @description Fallback resume cursor sequence when Last-Event-ID header is absent. */
                after_seq?: number | null;
            };
            header?: {
                /** @description Standard SSE resume cursor formatted as {run_id}:{seq} or seq. */
                "Last-Event-ID"?: string | null;
            };
            path: {
                thread_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Standard SSE frames carrying id: {run_id}:{seq}. Resumes strictly after the given cursor, replays persisted events when omitted, or immediately returns terminal done/error frame within retention window. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": unknown;
                    "text/event-stream": unknown;
                };
            };
            /** @description Authenticated staff does not own this background run. */
            403: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
            /** @description No active background run or retained run events for the given WorkThread. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    streamWorkspaceThreadProgress: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                thread_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Calm business-readable progress frames followed by final detail. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": unknown;
                    "text/event-stream": unknown;
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    updateWorkspaceThreadViewState: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                thread_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["UpdateThreadViewStateRequest"];
            };
        };
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ThreadViewStateResponse"];
                };
            };
            /** @description Validation Error */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HTTPValidationError"];
                };
            };
        };
    };
    getHealthz: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HealthzResponse"];
                };
            };
        };
    };
    getReadyz: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Successful Response */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ReadyzResponse"];
                };
            };
            /** @description Service Unavailable */
            503: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ReadyzResponse"];
                };
            };
        };
    };
}
