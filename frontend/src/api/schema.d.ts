/**
 * This file was auto-generated from src/api/openapi.json.
 * Do not edit manually. Run: npm run api:generate
 */

export interface paths {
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
        /** Execute synchronous HITL approval action (approve/edit_and_approve/reject_and_takeover/escalate) */
        post: operations["executeApprovalAction"];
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
        /** Execute a pending inline action confirmation card (escalate / takeover / amend) */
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
         * ActorRole
         * @description Internal workbench operator role enforcing approval boundaries.
         * @enum {string}
         */
        ActorRole: "CaseSpecialist" | "ComplianceReviewer";
        /**
         * AgUiRunRequest
         * @description Request payload to drive a deferred Ticket or ComplianceReview run via AG-UI SSE.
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
         * @description Operator review action on a pending ApprovalRequest.
         * @enum {string}
         */
        ApprovalAction: "approve" | "edit_and_approve" | "reject_and_takeover" | "escalate";
        /**
         * ApprovalActionRequest
         * @description Unified request payload for all 4 synchronous HITL approval actions.
         */
        ApprovalActionRequest: {
            action: components["schemas"]["ApprovalAction"];
            /**
             * Decision Note
             * @description Optional operator rationale, rejection reason, or escalation reason.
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
            /** @description Optional edited risk_level (edit_and_approve) or upward escalation target. */
            risk_level?: components["schemas"]["RiskLevel"] | null;
            /** @description Optional edited ComplianceVerdict (ComplianceReview edit_and_approve). */
            verdict?: components["schemas"]["ComplianceVerdict"] | null;
        };
        /**
         * ApprovalActionResponse
         * @description Synchronous outcome of executing one of the 4 HITL approval actions.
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
         * @description Lifecycle status of an ApprovalRequest.
         * @enum {string}
         */
        ApprovalStatus: "pending" | "approved" | "edited_approved" | "rejected_takeover";
        /**
         * ComplianceReviewEventRequest
         * @description Standard event payload for ingesting a B-side Client ComplianceReview request.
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
         * @description Unified response for sync (200 OK) and deferred (202 Accepted) review intake.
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
         * @description Lifecycle status of a Client ComplianceReview.
         * @enum {string}
         */
        ComplianceReviewStatus: "processing" | "pending_approval" | "completed" | "human_takeover";
        /**
         * ComplianceReviewType
         * @description Submission category for a B-side Client ComplianceReview.
         * @enum {string}
         */
        ComplianceReviewType: "job_posting" | "management_script" | "settlement_batch";
        /**
         * ComplianceVerdict
         * @description Compliance assessment verdict for a ComplianceReview.
         * @enum {string}
         */
        ComplianceVerdict: "pass" | "pass_with_edits" | "block";
        /**
         * ComplianceViolation
         * @description Structured compliance violation item & remediation suggestion for ComplianceReview.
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
         * @description Payload for single primary CTA confirmation on a pending WorkThread.
         */
        ConfirmWorkThreadRequest: {
            /** Decision Note */
            decision_note?: string | null;
            /** Edited Content */
            edited_content?: string | null;
        };
        /**
         * CopilotDiffItem
         * @description Before/after compliance rewrite comparison row for ad-hoc pre-review.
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
         * @description Copyable and editable ad-hoc compliance rewrite card (zero DB write side effects).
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
         * @description User message submitted inside a Copilot WorkThread.
         */
        CopilotMessageRequest: {
            /** Content */
            content: string;
        };
        /**
         * CopilotMessageResponse
         * @description Updated WorkThreadDetail plus optional copyable ad-hoc compliance draft.
         */
        CopilotMessageResponse: {
            copilot_draft?: components["schemas"]["CopilotDraftPayload"] | null;
            thread: components["schemas"]["WorkThreadDetail"];
        };
        /**
         * CreateWorkThreadRequest
         * @description Optional payload to create a new Copilot WorkThread.
         */
        CreateWorkThreadRequest: {
            /** Title */
            title?: string | null;
        };
        /**
         * EditDiffResult
         * @description Structured diff between AI original DispositionPlan draft and human final output.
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
         * EvidenceCitation
         * @description Traceable citation supporting a DispositionPlan conclusion (GLOSSARY.md).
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
         * @description Authoritative record source backing an EvidenceCitation.
         * @enum {string}
         */
        EvidenceSourceType: "ShiftRecord" | "PayoutItem" | "SettlementBatch" | "ClientEmployeeDirectory" | "ComplianceRule";
        /**
         * EvidenceVerificationStatus
         * @description Deterministic post-guard verification outcome for an EvidenceCitation.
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
         * @description Pure liveness response (no DB or external dependency checks).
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
         * OutboundOrigin
         * @description Origin of an immutable OutboundMessage determining mandatory AI disclosure label.
         * @enum {string}
         */
        OutboundOrigin: "ai_auto" | "ai_approved" | "ai_edited_approved" | "human_takeover" | "human_amend";
        /**
         * PreviousViolationCheck
         * @description Item-by-item remediation verification against a chained prior ComplianceReview.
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
         * @description Single readiness subsystem check result.
         */
        ReadinessCheckResult: {
            /** Detail */
            detail: string;
            /** Ok */
            ok: boolean;
        };
        /**
         * ReadyzResponse
         * @description Readiness probe payload aggregated across DB, migrations, and static configs.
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
         * @description Append-Only post-closure correction request (`Reopen & Amend`).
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
         * @description Outcome of Append-Only Reopen & Amend operation.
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
         * RiskLevel
         * @description Compliance and dispute severity tier determining auto-close vs HITL approval.
         * @enum {string}
         */
        RiskLevel: "low" | "medium" | "high";
        /**
         * SandboxResetResponse
         * @description Response payload returned after an idempotent Demo Sandbox reset.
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
         * @description Single preset Demo Sandbox scenario exposed read-only for the Event Simulator.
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
         * @description Read-only catalog of the 10 preset Demo Sandbox scenarios.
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
         * SendThreadMessageRequest
         * @description Natural-language conversational action command on a Ticket or ComplianceReview thread.
         */
        SendThreadMessageRequest: {
            /** Content */
            content: string;
        };
        /**
         * StaffLoginRequest
         * @description Email or phone + password login payload.
         */
        StaffLoginRequest: {
            /** Account */
            account: string;
            /** Password */
            password: string;
        };
        /**
         * StaffLogoutResponse
         * @description Logout confirmation payload.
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
         * @description Authenticated internal staff profile (role determined strictly by server).
         */
        StaffProfileResponse: {
            /** Display Name */
            display_name: string;
            /** Email */
            email: string;
            /** Id */
            id: string;
            /** Phone */
            phone: string | null;
            role: components["schemas"]["ActorRole"];
        };
        /**
         * SystemInfoResponse
         * @description Authenticated system runtime summary.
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
         * @description Human-authored reply finalizing a WorkItem in `human_takeover` status.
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
         * @description Outcome of submitting a human-authored takeover reply.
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
         * TicketMessageEventRequest
         * @description Standard event payload for ingesting a Worker Ticket message.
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
         * @description Unified response returned for both sync (200 OK) and deferred (202 Accepted) intake.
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
         * @description Lifecycle status of a Worker service Ticket.
         * @enum {string}
         */
        TicketStatus: "processing" | "pending_approval" | "resolved" | "human_takeover";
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
         * @description Unified conversation detail for Variant A workspace canvas.
         */
        WorkThreadDetail: {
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
            /** Messages */
            messages?: components["schemas"]["WorkThreadMessageView"][];
            /** Owner Staff Id */
            owner_staff_id?: string | null;
            /** Read Only Reason */
            read_only_reason?: string | null;
            /** Risk Label */
            risk_label: string;
            /**
             * Risk Level
             * @enum {string}
             */
            risk_level: "low" | "medium" | "high" | "neutral";
            /** Sent Messages */
            sent_messages?: string[];
            /** Sent Summary */
            sent_summary?: string | null;
            /**
             * Status
             * @enum {string}
             */
            status: "pending" | "resolved" | "auto_closed" | "escalated" | "human_takeover" | "chatting";
            /** Subtitle */
            subtitle: string;
            /** Title */
            title: string;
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
         * @description Role-scoped thread list grouped into pending and recent sections.
         */
        WorkThreadListResponse: {
            /** Pending */
            pending: components["schemas"]["WorkThreadSummary"][];
            /** Recent */
            recent: components["schemas"]["WorkThreadSummary"][];
        };
        /**
         * WorkThreadMessageView
         * @description Single message turn in a WorkThread conversation stream.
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
        };
        /**
         * WorkThreadSummary
         * @description Sidebar thread item under 待你确认 or 近期记录.
         */
        WorkThreadSummary: {
            assigned_role?: components["schemas"]["ActorRole"] | null;
            /**
             * Category
             * @enum {string}
             */
            category: "Ticket" | "ComplianceReview" | "Copilot";
            /** Entity Id */
            entity_id?: string | null;
            /** Entity Type */
            entity_type?: ("Ticket" | "ComplianceReview") | null;
            /** Id */
            id: string;
            /** Risk Label */
            risk_label: string;
            /**
             * Risk Level
             * @enum {string}
             */
            risk_level: "low" | "medium" | "high" | "neutral";
            /**
             * Status
             * @enum {string}
             */
            status: "pending" | "resolved" | "auto_closed" | "escalated" | "human_takeover" | "chatting";
            /** Subtitle */
            subtitle: string;
            /** Title */
            title: string;
            /**
             * Updated At
             * Format: date-time
             */
            updated_at: string;
            /** Updated At Label */
            updated_at_label: string;
        };
        /**
         * WorkspaceActionConfirm
         * @description Lightweight inline confirmation card driven by backend ActionProposal metadata.
         */
        WorkspaceActionConfirm: {
            /** Confirm Label */
            confirm_label: string;
            /** Description */
            description: string;
            /** Id */
            id: string;
            /** Kind */
            kind: string;
            /**
             * Resolved
             * @default false
             */
            resolved: boolean;
            /** Success Message */
            success_message?: string | null;
            /** Title */
            title: string;
        };
        /**
         * WorkspaceDiffItem
         * @description Before/after compliance rewrite comparison row.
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
         * @description Editable draft card waiting for explicit human confirmation.
         */
        WorkspaceDraftView: {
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
         * @description Clean business-readable evidence citation (zero raw technical/trace fields).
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
         * @description Structured fact summary card embedded inside an AI message.
         */
        WorkspaceFactCard: {
            /** Items */
            items?: components["schemas"]["WorkspaceFactPair"][];
            /** Title */
            title: string;
        };
        /**
         * WorkspaceFactPair
         * @description Single key-value pair displayed inside a conversation fact card.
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
         * @description Unified thread mutation response returning refreshed WorkThreadDetail.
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
                /** @description Legacy operator role header; rejected with 403 if conflicting with StaffAccount session */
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
                /** @description Legacy operator role header; rejected with 403 if conflicting with StaffAccount session */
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
                /** @description Legacy operator role header; rejected with 403 if conflicting with StaffAccount session */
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
                /** @description Case-insensitive substring filter on title and subtitle */
                q?: string | null;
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
        requestBody?: never;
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
