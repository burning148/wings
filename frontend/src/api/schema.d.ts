/**
 * This file was auto-generated from src/api/openapi.json.
 * Do not edit manually. Run: npm run api:generate
 */

export interface paths {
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
