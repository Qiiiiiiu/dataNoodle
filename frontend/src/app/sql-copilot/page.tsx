"use client";

import { useState } from "react";
import { CheckCircle2, FileText, Play, Sparkles } from "lucide-react";
import { api, SqlCopilotResponse } from "@/lib/api";

const PRESETS = [
  "帮我拉取近 30 天华东区高价值复购用户的分析宽表",
  "统计近 15 天各地区、各品类、各渠道的销售订单和客单价",
];

export default function SqlCopilotPage() {
  const [requirement, setRequirement] = useState(PRESETS[0]);
  const [dialect, setDialect] = useState<"duckdb" | "doris" | "trino">("duckdb");
  const [clarifications, setClarifications] = useState<Record<string, string>>({});
  const [result, setResult] = useState<SqlCopilotResponse | null>(null);
  const [activeTab, setActiveTab] = useState<"sql" | "dbt" | "sample" | "dq">("sql");
  const [loading, setLoading] = useState(false);
  const [docNotice, setDocNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const runAnalyze = async (customClarifications?: Record<string, string>, useDefaults = false) => {
    setLoading(true);
    setError(null);
    setDocNotice(null);
    try {
      const res = await api.analyzeSqlCopilot({
        requirement,
        target_dialect: dialect,
        clarifications: customClarifications ?? clarifications,
        use_defaults: useDefaults,
      });
      setResult(res);
      if (res.status === "needs_clarification" && res.clarification_questions) {
        const defaults: Record<string, string> = {};
        for (const q of res.clarification_questions) {
          defaults[q.key] = q.recommended_default;
        }
        setClarifications(defaults);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "需求分析失败");
    } finally {
      setLoading(false);
    }
  };

  const handoffToDoc = async () => {
    if (!result?.generated_sql || !result.model_name) return;
    try {
      const doc = await api.generateSqlDoc({
        doc_key: `sql:${result.model_name}`,
        title: `${result.model_name} 需求口径说明书`,
        sql: result.generated_sql,
        dialect: result.target_dialect || dialect,
      });
      setDocNotice(
        `已一键生成口径文档 ${doc.doc_key} (v${doc.version})，可在左侧「数据口径文档」查看与认证发布！`
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "生成口径文档失败");
    }
  };

  return (
    <div className="mx-auto max-w-5xl space-y-6 p-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">能力 2：业务需求分析并生成 SQL</h1>
        <p className="mt-1 text-sm text-slate-500">
          需求拆解 → 主动澄清口径歧义 → 多段 CTE / dbt 规范 SQL 生成 → EXPLAIN Dry-Run 与样例试跑
        </p>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap gap-2">
            {PRESETS.map((p) => (
              <button
                key={p}
                onClick={() => {
                  setRequirement(p);
                  setClarifications({});
                  setResult(null);
                }}
                className="rounded-full bg-slate-100 px-3 py-1 text-xs text-slate-700 hover:bg-brand-50 hover:text-brand-700"
              >
                示例：{p}
              </button>
            ))}
          </div>
          <div className="flex items-center gap-2 text-xs">
            <span className="text-slate-500">目标方言：</span>
            <select
              value={dialect}
              onChange={(e) => setDialect(e.target.value as "duckdb" | "doris" | "trino")}
              className="rounded-lg border border-slate-300 px-2.5 py-1 font-mono"
            >
              <option value="duckdb">duckdb</option>
              <option value="doris">doris (阿里云 SelectDB)</option>
              <option value="trino">trino (AWS Athena)</option>
            </select>
          </div>
        </div>

        <textarea
          rows={3}
          value={requirement}
          onChange={(e) => setRequirement(e.target.value)}
          placeholder="描述你的复杂取数或数仓建模需求..."
          className="mt-3 w-full rounded-xl border border-slate-300 p-3 text-sm outline-none focus:border-brand-500 focus:ring-2 focus:ring-brand-100"
        />

        <div className="mt-3 flex flex-wrap gap-2">
          <button
            disabled={loading || !requirement.trim()}
            onClick={() => void runAnalyze({}, false)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-700 disabled:opacity-50"
          >
            <Sparkles className="h-4 w-4" />
            分析需求并检测歧义
          </button>
          <button
            disabled={loading || !requirement.trim()}
            onClick={() => void runAnalyze({}, true)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            <Play className="h-4 w-4" />
            使用推荐口径直接生成
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
          {error}
        </div>
      )}
      {docNotice && (
        <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800">
          {docNotice}
        </div>
      )}

      {result?.status === "needs_clarification" && result.clarification_questions && (
        <div className="rounded-xl border border-amber-200 bg-amber-50/70 p-5 space-y-4">
          <div className="text-sm font-semibold text-amber-900">{result.message}</div>
          {result.clarification_questions.map((q) => (
            <div key={q.key} className="rounded-lg bg-white p-4 shadow-sm">
              <div className="text-sm font-medium text-slate-800">{q.question}</div>
              <div className="mt-2.5 flex flex-wrap gap-2">
                {q.options.map((opt) => {
                  const selected = clarifications[q.key] === opt;
                  return (
                    <button
                      key={opt}
                      onClick={() => setClarifications((prev) => ({ ...prev, [q.key]: opt }))}
                      className={`rounded-lg border px-3 py-1.5 text-xs transition ${
                        selected
                          ? "border-brand-600 bg-brand-50 font-semibold text-brand-700"
                          : "border-slate-200 bg-slate-50 text-slate-700 hover:border-slate-300"
                      }`}
                    >
                      {opt}
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
          <button
            disabled={loading}
            onClick={() => void runAnalyze(clarifications, false)}
            className="rounded-lg bg-brand-600 px-5 py-2 text-sm font-medium text-white hover:bg-brand-700 disabled:opacity-50"
          >
            确认以上口径并生成 SQL + Dry-Run 校验
          </button>
        </div>
      )}

      {result?.status === "ready" && (
        <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="font-mono text-sm font-bold text-slate-900">
                {result.model_name}
              </span>
              <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-0.5 font-medium text-emerald-700">
                <CheckCircle2 className="h-3.5 w-3.5" />
                AST 只读校验通过
              </span>
              <span
                className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 font-medium ${
                  result.verification?.explain_valid
                    ? "bg-emerald-50 text-emerald-700"
                    : "bg-rose-50 text-rose-700"
                }`}
              >
                EXPLAIN Dry-Run: {result.verification?.explain_valid ? "通过" : "失败"}
              </span>
              <span className="rounded-full bg-sky-50 px-2.5 py-0.5 text-sky-700">
                LIMIT 10 试跑: {result.verification?.sample_row_count} 行 ({result.verification?.sample_elapsed_ms} ms)
              </span>
            </div>

            <button
              onClick={() => void handoffToDoc()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-brand-200 bg-brand-50 px-3 py-1.5 text-xs font-semibold text-brand-700 hover:bg-brand-100"
            >
              <FileText className="h-3.5 w-3.5" />
              一键生成口径文档
            </button>
          </div>

          {result.analysis_steps && result.analysis_steps.length > 0 && (
            <div className="rounded-lg bg-slate-50 p-3 text-xs text-slate-700">
              <div className="font-semibold text-slate-800">需求拆解摘要：</div>
              <ul className="mt-1 space-y-0.5">
                {result.analysis_steps.map((s) => (
                  <li key={s}>• {s}</li>
                ))}
              </ul>
            </div>
          )}

          <div className="flex gap-2 border-b border-slate-200 text-xs font-medium">
            {(
              [
                ["sql", "生产级 CTE SQL"],
                ["sample", `样例试跑 (${result.sample_preview?.rows.length || 0} 行)`],
                ["dbt", "dbt 模型 & 测试"],
                ["dq", "建议质量断言"],
              ] as const
            ).map(([k, label]) => (
              <button
                key={k}
                onClick={() => setActiveTab(k)}
                className={`border-b-2 px-3 py-2 ${
                  activeTab === k
                    ? "border-brand-600 text-brand-700"
                    : "border-transparent text-slate-500 hover:text-slate-800"
                }`}
              >
                {label}
              </button>
            ))}
          </div>

          {activeTab === "sql" && (
            <pre className="overflow-x-auto rounded-xl bg-slate-900 p-4 font-mono text-xs text-slate-100">
              {result.generated_sql}
            </pre>
          )}

          {activeTab === "sample" && result.sample_preview && (
            <div className="overflow-x-auto rounded-lg border border-slate-200">
              <table className="min-w-full divide-y divide-slate-200 text-xs">
                <thead className="bg-slate-50">
                  <tr>
                    {result.sample_preview.columns.map((c) => (
                      <th key={c} className="px-3 py-2 text-left font-semibold text-slate-600">
                        {c}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {result.sample_preview.rows.map((r, idx) => (
                    <tr key={idx}>
                      {result.sample_preview!.columns.map((c) => (
                        <td key={c} className="whitespace-nowrap px-3 py-1.5 text-slate-700">
                          {String(r[c] ?? "")}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {activeTab === "dbt" && result.dbt_artifact && (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <div>
                <div className="mb-1 text-xs font-semibold text-slate-700">
                  {result.dbt_artifact.model_file}
                </div>
                <pre className="overflow-x-auto rounded-xl bg-slate-900 p-3 font-mono text-[11px] text-slate-100">
                  {result.dbt_artifact.model_sql}
                </pre>
              </div>
              <div>
                <div className="mb-1 text-xs font-semibold text-slate-700">schema.yml 测试断言</div>
                <pre className="overflow-x-auto rounded-xl bg-slate-900 p-3 font-mono text-[11px] text-slate-100">
                  {result.dbt_artifact.schema_yml}
                </pre>
              </div>
            </div>
          )}

          {activeTab === "dq" && result.suggested_quality_checks && (
            <div className="space-y-2 text-xs">
              {result.suggested_quality_checks.map((chk, idx) => (
                <div key={idx} className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                  <div className="font-semibold text-slate-800">
                    列 <code>{chk.column}</code> · 规则 <code>{chk.check}</code>
                  </div>
                  <pre className="mt-1 font-mono text-[11px] text-slate-600">{chk.sql_hint}</pre>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
