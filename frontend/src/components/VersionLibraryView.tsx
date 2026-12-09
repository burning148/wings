import { useCallback, useEffect, useMemo, useState } from "react";
import {
  fetchComplianceRules,
  fetchPrompts,
  type ActorRole,
  type CityParametersSummary,
  type ComplianceRuleView,
  type PromptProvenanceDetail,
} from "../api/client";
import { RiskBadge } from "./badges";

interface VersionLibraryViewProps {
  actorRole: ActorRole;
  accessToken: string;
}

type LibrarySection = "prompts" | "rules";

const UNTRUSTED_DELIMITERS = [
  "<untrusted_worker_message>",
  "</untrusted_worker_message>",
  "<untrusted_client_submission>",
  "</untrusted_client_submission>",
];

const PARAM_LABEL_MAP: Record<string, string> = {
  min_monthly_wage_cny: "月最低工资 (¥)",
  min_hourly_wage_cny: "小时最低工资 (¥)",
  overtime_weekday_multiplier: "工作日加班倍率",
  overtime_restday_multiplier: "休息日加班倍率",
  overtime_holiday_multiplier: "法定节假日倍率",
  high_temp_allowance_monthly_cny: "高温津贴标准 (¥/月)",
  high_temp_start_month: "高温津贴起始月",
  high_temp_end_month: "高温津贴结束月",
  max_weekly_hours: "周最高工时上限",
};

export function VersionLibraryView({ actorRole, accessToken }: VersionLibraryViewProps) {
  const [section, setSection] = useState<LibrarySection>("prompts");

  // Prompts state
  const [loadingPrompts, setLoadingPrompts] = useState(false);
  const [prompts, setPrompts] = useState<PromptProvenanceDetail[]>([]);
  const [selectedPromptVersion, setSelectedPromptVersion] = useState<string | null>(null);

  // ComplianceRules state
  const [loadingRules, setLoadingRules] = useState(false);
  const [ruleSetVersion, setRuleSetVersion] = useState<string>("");
  const [rules, setRules] = useState<ComplianceRuleView[]>([]);
  const [allCategories, setAllCategories] = useState<string[]>([]);
  const [cityParameters, setCityParameters] = useState<Record<string, CityParametersSummary>>({});
  const [jurisdictionFilter, setJurisdictionFilter] = useState<string>("");
  const [categoryFilter, setCategoryFilter] = useState<string>("");

  const loadPrompts = useCallback(async () => {
    setLoadingPrompts(true);
    try {
      const res = await fetchPrompts(actorRole, accessToken);
      if (res.ok && res.data) {
        setPrompts(res.data.prompts);
        setSelectedPromptVersion((prev) =>
          prev && res.data?.prompts.some((p) => p.prompt_version === prev)
            ? prev
            : (res.data?.prompts[0]?.prompt_version ?? null),
        );
      }
    } finally {
      setLoadingPrompts(false);
    }
  }, [accessToken, actorRole]);

  const loadRules = useCallback(async () => {
    setLoadingRules(true);
    try {
      const res = await fetchComplianceRules(actorRole, {
        cityCode: jurisdictionFilter || undefined,
        category: categoryFilter || undefined,
        accessToken,
      });
      if (res.ok && res.data) {
        setRuleSetVersion(res.data.rule_set_version);
        setRules(res.data.rules);
        if (!jurisdictionFilter && !categoryFilter) {
          setCityParameters(res.data.city_parameters);
          const cats = Array.from(new Set(res.data.rules.map((r) => r.category))).sort();
          setAllCategories(cats);
        }
      }
    } finally {
      setLoadingRules(false);
    }
  }, [accessToken, actorRole, categoryFilter, jurisdictionFilter]);

  useEffect(() => {
    void loadPrompts();
  }, [loadPrompts]);

  useEffect(() => {
    void loadRules();
  }, [loadRules]);

  const activePrompt = useMemo(
    () => prompts.find((p) => p.prompt_version === selectedPromptVersion) ?? prompts[0] ?? null,
    [prompts, selectedPromptVersion],
  );

  const detectedDelimiters = useMemo(
    () =>
      activePrompt
        ? UNTRUSTED_DELIMITERS.filter((tag) => activePrompt.system_prompt.includes(tag))
        : [],
    [activePrompt],
  );

  return (
    <main className="flex-1 scroll-y version-library-shell" data-testid="version-library-view">
      {/* Read-Only Governance Banner */}
      <div
        className="alert-banner alert-info"
        data-testid="version-library-readonly-banner"
      >
        <strong>Git 唯一真相源 · 只读检视（禁止在线热更）</strong>
        <span>
          一期所有 Prompt 模板（<code>config/prompts/</code>）与结构化合规规则（
          <code>config/compliance_rules/</code>）均采用 Code-as-Config 静态版本化治理，严禁在线编辑或热更新绕过离线
          L1/L2 Eval 门禁。
        </span>
      </div>

      {/* Section Switcher */}
      <div className="flex items-center justify-between gap-8 wrap">
        <div className="tabs" role="tablist" aria-label="只读版本库分区">
          <button
            type="button"
            role="tab"
            aria-selected={section === "prompts"}
            className={`tab-btn ${section === "prompts" ? "active" : ""}`}
            data-testid="versions-subtab-prompts"
            onClick={() => setSection("prompts")}
          >
            Git Prompt 版本清单 ({prompts.length})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={section === "rules"}
            className={`tab-btn ${section === "rules" ? "active" : ""}`}
            data-testid="versions-subtab-rules"
            onClick={() => setSection("rules")}
          >
            版本化 ComplianceRule 与双城参数 ({rules.length})
          </button>
        </div>

        <div className="flex items-center gap-6">
          {ruleSetVersion ? (
            <span className="badge badge-neutral mono" data-testid="versions-ruleset-badge">
              rule_set_version: {ruleSetVersion}
            </span>
          ) : null}
          <span className="badge badge-low">READ-ONLY</span>
        </div>
      </div>

      {/* Section 1: Git Prompt Registry */}
      {section === "prompts" ? (
        <section className="version-prompts-grid" data-testid="version-library-prompts-panel">
          <div className="card">
            <div className="card-header">
              <span>已注册 Git Prompt 模板</span>
              <span className="muted">{prompts.length} 个</span>
            </div>
            <div className="card-body" style={{ padding: 0 }}>
              {loadingPrompts && prompts.length === 0 ? (
                <div style={{ padding: 16 }} className="muted">
                  正在加载 Git Prompt 清单...
                </div>
              ) : (
                prompts.map((p) => {
                  const selected = activePrompt?.prompt_version === p.prompt_version;
                  return (
                    <button
                      key={p.prompt_version}
                      type="button"
                      data-testid={`prompt-list-item-${p.key}`}
                      className={`queue-item ${selected ? "selected" : ""}`}
                      onClick={() => setSelectedPromptVersion(p.prompt_version)}
                    >
                      <div className="flex items-center justify-between gap-4">
                        <strong className="mono">{p.key}</strong>
                        <span className="badge badge-low">只读</span>
                      </div>
                      <div className="mono muted" style={{ fontSize: 11.5, marginTop: 3 }}>
                        {p.prompt_version}
                      </div>
                      <div className="muted" style={{ fontSize: 11.5, marginTop: 3 }}>
                        {p.description}
                      </div>
                      <div className="faint mono" style={{ fontSize: 10.5, marginTop: 4 }}>
                        {p.source_file} · sha256:{p.content_sha256.slice(0, 12)}...
                      </div>
                    </button>
                  );
                })
              )}
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <span>
                {activePrompt ? (
                  <>
                    只读检视 · <code className="mono">{activePrompt.prompt_version}</code>
                  </>
                ) : (
                  "选择左侧 Prompt 查看全文"
                )}
              </span>
              {activePrompt ? (
                <span className="mono muted">{activePrompt.source_file}</span>
              ) : null}
            </div>
            <div className="card-body flex-col gap-12">
              {activePrompt ? (
                <>
                  <div className="ev-kv" style={{ marginTop: 0, paddingTop: 0, borderTop: "none" }}>
                    <span className="muted">名称 / 版本：</span>
                    <span className="mono">
                      {activePrompt.name} / {activePrompt.version}
                    </span>
                    <span className="muted">SHA-256 指纹：</span>
                    <span className="mono" style={{ wordBreak: "break-all" }}>
                      {activePrompt.content_sha256}
                    </span>
                    <span className="muted">防注入分隔符：</span>
                    <span className="flex gap-4 wrap">
                      {detectedDelimiters.map((tag) => (
                        <code key={tag} className="badge badge-medium mono">
                          {tag}
                        </code>
                      ))}
                    </span>
                  </div>
                  <pre className="code-view" data-testid="version-library-prompt-viewer">
                    {activePrompt.system_prompt}
                  </pre>
                </>
              ) : (
                <div className="muted">暂无可展示的 Git Prompt 模板</div>
              )}
            </div>
          </div>
        </section>
      ) : (
        /* Section 2: Versioned ComplianceRules & SH/SZ City Parameters */
        <section className="flex-col gap-12" data-testid="version-library-rules-panel">
          {/* Shanghai & Shenzhen City Labor Parameters Cards */}
          <div className="city-params-grid">
            {(["SH", "SZ"] as const).map((code) => {
              const city = cityParameters[code];
              return (
                <div
                  key={code}
                  className="card"
                  data-testid={`city-params-${code}`}
                >
                  <div className="card-header">
                    <span>
                      {city ? `${city.city_name} (${city.city_code})` : code} · 地方用工参数基线
                    </span>
                    <span className="badge badge-neutral mono">
                      {city?.rule_refs.length ?? 0} 条规则
                    </span>
                  </div>
                  <div className="card-body">
                    {city ? (
                      <>
                        <div className="city-kv-grid">
                          {Object.entries(city.parameters).map(([k, v]) => (
                            <div key={k} className="city-kv-item">
                              <span className="muted" style={{ fontSize: 11.5 }}>
                                {PARAM_LABEL_MAP[k] ?? k}
                              </span>
                              <strong className="mono" style={{ fontSize: 14 }}>
                                {String(v)}
                              </strong>
                            </div>
                          ))}
                        </div>
                        <div className="flex gap-4 wrap" style={{ marginTop: 8 }}>
                          {city.rule_refs.map((ref) => (
                            <span key={ref} className="badge badge-neutral mono">
                              {ref}
                            </span>
                          ))}
                        </div>
                      </>
                    ) : (
                      <div className="muted">正在加载城市参数...</div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>

          {/* Filter Bar */}
          <div className="card">
            <div className="card-header">
              <div className="flex items-center gap-8 wrap">
                <span>版本化 ComplianceRule 权威规则表 ({rules.length})</span>
                <div className="filter-group" role="group" aria-label="适用地区筛选">
                  {[
                    { value: "", label: "全部" },
                    { value: "national", label: "全国红线 national" },
                    { value: "SH", label: "上海 SH" },
                    { value: "SZ", label: "深圳 SZ" },
                  ].map((opt) => (
                    <button
                      key={opt.value || "all"}
                      type="button"
                      className={`btn-xs ${jurisdictionFilter === opt.value ? "btn-primary" : ""}`}
                      data-testid={`rules-filter-jurisdiction-${opt.value || "all"}`}
                      onClick={() => setJurisdictionFilter(opt.value)}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              </div>

              <select
                aria-label="规则类别筛选"
                data-testid="rules-filter-category"
                className="toolbar-select"
                value={categoryFilter}
                onChange={(e) => setCategoryFilter(e.target.value)}
              >
                <option value="">全部类别</option>
                {allCategories.map((cat) => (
                  <option key={cat} value={cat}>
                    {cat}
                  </option>
                ))}
              </select>
            </div>

            <div className="card-body" style={{ padding: 0, overflowX: "auto" }}>
              {loadingRules ? (
                <div style={{ padding: 16 }} className="muted">
                  正在加载版本化合规规则...
                </div>
              ) : rules.length === 0 ? (
                <div style={{ padding: 16 }} className="muted">
                  当前筛选条件下无匹配的 ComplianceRule
                </div>
              ) : (
                <table className="rules-table" data-testid="compliance-rules-table">
                  <thead>
                    <tr>
                      <th>rule_code@version</th>
                      <th>地区 / 类别</th>
                      <th>最低风险</th>
                      <th>规则标题与权威依据</th>
                      <th>合规判定摘要与改写指引</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rules.map((rule) => (
                      <tr key={rule.rule_ref} data-testid="compliance-rule-row">
                        <td className="mono" style={{ whiteSpace: "nowrap", fontWeight: 700 }}>
                          {rule.rule_ref}
                        </td>
                        <td>
                          <div className="flex flex-col gap-4">
                            <span className="badge badge-neutral mono">{rule.jurisdiction}</span>
                            <span className="muted mono" style={{ fontSize: 11 }}>
                              {rule.category}
                            </span>
                          </div>
                        </td>
                        <td>
                          <RiskBadge level={rule.min_risk_level} />
                        </td>
                        <td>
                          <div style={{ fontWeight: 600 }}>{rule.title}</div>
                          <div className="muted" style={{ fontSize: 11.5, marginTop: 2 }}>
                            {rule.citation_title}
                          </div>
                        </td>
                        <td>
                          <div>{rule.summary}</div>
                          {rule.rewrite_guidance ? (
                            <div
                              className="muted"
                              style={{
                                fontSize: 11.5,
                                marginTop: 4,
                                padding: "4px 7px",
                                background: "var(--surface-subtle)",
                                borderRadius: 5,
                              }}
                            >
                              <strong>改写指引：</strong>
                              {rule.rewrite_guidance}
                            </div>
                          ) : null}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        </section>
      )}
    </main>
  );
}
