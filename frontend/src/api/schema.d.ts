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
    "/api/v1/compliance-rules": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List active Git-versioned ComplianceRules and SH/SZ municipal labor parameters */
        get: operations["listComplianceRules"];
        put?: never;
        post?: never;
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
         * @description Request payload to drive a deferred Ticket turn and stream AG-UI SSE frames.
         */
        AgUiRunRequest: {
            /** Entity Id */
            entity_id: string;
            /**
             * Entity Type
             * @default Ticket
             * @constant
             */
            entity_type: "Ticket";
            /** Thread Id */
            thread_id?: string | null;
            /** Turn No */
            turn_no: number;
        };
        /**
         * CityParametersSummary
         * @description Aggregated active municipal labor parameters for a supported city (SH / SZ).
         */
        CityParametersSummary: {
            /**
             * City Code
             * @enum {string}
             */
            city_code: "SH" | "SZ";
            /** City Name */
            city_name: string;
            /** Parameters */
            parameters: {
                [key: string]: string | number | boolean;
            };
            /** Rule Refs */
            rule_refs: string[];
            /** Rule Set Version */
            rule_set_version: string;
            /** Rules */
            rules: components["schemas"]["ComplianceRuleView"][];
        };
        /**
         * ComplianceRuleView
         * @description Read-only authoritative view of a persisted ComplianceRule.
         */
        ComplianceRuleView: {
            /** Category */
            category: string;
            /** Citation Title */
            citation_title: string;
            /**
             * Effective From
             * Format: date
             */
            effective_from: string;
            /** Effective To */
            effective_to: string | null;
            /** Is Active */
            is_active: boolean;
            /**
             * Jurisdiction
             * @enum {string}
             */
            jurisdiction: "national" | "SH" | "SZ";
            min_risk_level: components["schemas"]["RiskLevel"];
            /** Numeric Params */
            numeric_params: {
                [key: string]: string | number | boolean;
            };
            /** Rewrite Guidance */
            rewrite_guidance: string;
            /** Rule Code */
            rule_code: string;
            /** Rule Ref */
            rule_ref: string;
            /** Rule Set Version */
            rule_set_version: string;
            /** Search Keywords */
            search_keywords: string[];
            /** Summary */
            summary: string;
            /** Synonyms */
            synonyms: string[];
            /** Title */
            title: string;
            /** Version */
            version: string;
        };
        /**
         * ComplianceRulesListResponse
         * @description Read-only response payload for the ComplianceRule version library.
         */
        ComplianceRulesListResponse: {
            /** City Parameters */
            city_parameters: {
                [key: string]: components["schemas"]["CityParametersSummary"];
            };
            /** Empty Reason */
            empty_reason?: "unsupported_jurisdiction" | null;
            /** Rule Set Version */
            rule_set_version: string;
            /** Rules */
            rules: components["schemas"]["ComplianceRuleView"][];
            /** Supported Cities */
            supported_cities: string[];
            /** Total */
            total: number;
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
    listComplianceRules: {
        parameters: {
            query?: {
                /** @description Optional jurisdiction filter (national, SH, SZ, 上海, 深圳) */
                city_code?: string | null;
                /** @description Optional ComplianceRule category filter */
                category?: string | null;
                /** @description When filtering by SH or SZ, also include national core redline rules */
                include_national?: boolean;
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
                    "application/json": components["schemas"]["ComplianceRulesListResponse"];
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
