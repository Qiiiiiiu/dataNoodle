"use client";

import { useCallback, useEffect, useState } from "react";
import { Lock, RefreshCw, ShieldCheck, Sparkles } from "lucide-react";
import { api, HealthResponse, SemanticModel, TableMeta } from "@/lib/api";
import { TrustBadge } from "@/components/TrustBadge";

export default function GovernancePage() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [tables, setTables] = useState<TableMeta[]>([]);
  const [models, setModels] = useState<SemanticModel[]>([]);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    try {
      setError(null);
      const [h, t, m] = await Promise.all([
        api.health(),
        api.listTables(),
        api.listSemanticModels(),
      ]);
      setHealth(h);
      setTables(t);
      setModels(m);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载治理信息失败");
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const runAction = async (label: string, fn: () => Promise<unknown>) => {
    setBusyAction(label);
    setBanner(null);
    setError(null);
    try {
      const res = await fn();
      setBanner(`${label} 完成：${JSON.stringify(res)}`);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : `${label} 失败`);
    } finally {
      setBusyAction(null);
    }
  };

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">元数据与质量门禁中心</h1>
          <p className="mt-1 text-sm text-slate-500">
            L1 物理元数据只读同步 · L2 语义与枚举画像 · L3 下推巡检与 AI Trust Gate
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            disabled={!!busyAction}
            onClick={() => runAction("同步 L1 元数据", () => api.syncMetadata())}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            <RefreshCw className={`h-4 w-4 ${busyAction === "同步 L1 元数据" ? "animate-spin" : ""}`} />
            1. 同步 L1 元数据
          </button>
          <button
            disabled={!!busyAction}
            onClick={() => runAction("运行 L3 质量巡检", () => api.runQuality())}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            <ShieldCheck className="h-4 w-4 text-emerald-600" />
            2. 运行 L3 质量巡检
          </button>
          <button
            disabled={!!busyAction}
            onClick={() => runAction("同步 L2 语义索引", () => api.syncSemantic())}
            className="inline-flex items-center gap-1.5 rounded-lg bg-brand-600 px-3.5 py-2 text-sm font-medium text-white hover:bg-brand-700 disabled:opacity-50"
          >
            <Sparkles className="h-4 w-4" />
            3. 同步 L2 语义索引
          </button>
        </div>
      </div>

      {banner && (
        <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs text-emerald-800 break-all">
          {banner}
        </div>
      )}
      {error && (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
          {error}
        </div>
      )}

      {health && (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <div className="text-xs font-medium text-slate-500">应用元数据库 (OLTP)</div>
            <div className="mt-1 text-lg font-semibold text-slate-900">
              {health.app_db.dialect.toUpperCase()} ({health.app_db.journal_mode || "ready"})
            </div>
            <div className="mt-1 text-xs text-emerald-600">
              {health.app_db.connected ? "● 已连接" : "● 未连接"}
            </div>
          </div>
          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <div className="text-xs font-medium text-slate-500">上游模拟/云湖仓 (OLAP)</div>
            <div className="mt-1 text-lg font-semibold text-slate-900">
              {health.upstream_connector.connector_type} ({health.upstream_connector.engine_version || health.upstream_connector.dialect})
            </div>
            <div className="mt-1 text-xs text-emerald-600">
              {health.upstream_connector.connected ? "● 只读挂载就绪" : "● 文件未找到"}
            </div>
          </div>
          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <div className="text-xs font-medium text-slate-500">AI 推理运行模式</div>
            <div className="mt-1 text-lg font-semibold text-slate-900">{health.llm_mode}</div>
            <div className="mt-1 text-xs text-slate-500">
              配置 .env 中的 LLM_API_KEY 可切换远端大模型
            </div>
          </div>
        </div>
      )}

      <section className="space-y-3">
        <h2 className="text-lg font-semibold text-slate-900">L1 物理表资产与 L3 Trust Gate</h2>
        <div className="grid grid-cols-1 gap-4">
          {tables.map((t) => (
            <div key={t.id} className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-3">
                  <span className="font-mono text-base font-bold text-slate-900">
                    {t.schema_name}.{t.table_name}
                  </span>
                  <TrustBadge status={t.trust_state?.status} />
                </div>
                <div className="text-xs text-slate-500">
                  行数 <strong className="text-slate-700">{t.row_count}</strong> · 主键{" "}
                  <code>{t.primary_key_column || "-"}</code> · 时间列{" "}
                  <code>{t.time_column || "-"}</code>
                </div>
              </div>

              {t.trust_state && (
                <div className="mt-2 text-xs text-slate-600">
                  {t.trust_state.summary}（本次下推 SQL 数：{t.trust_state.executed_sql_count}）
                </div>
              )}

              <div className="mt-3 flex flex-wrap gap-1.5">
                {t.columns.map((c) => (
                  <span
                    key={c.column_name}
                    className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 font-mono text-xs ${
                      c.is_sensitive
                        ? "bg-rose-50 text-rose-700 ring-1 ring-rose-200"
                        : "bg-slate-100 text-slate-700"
                    }`}
                  >
                    {c.is_sensitive && <Lock className="h-3 w-3" />}
                    {c.column_name}
                    <span className="text-[10px] text-slate-400">{c.data_type}</span>
                  </span>
                ))}
              </div>

              {t.enum_profiles.length > 0 && (
                <div className="mt-3 rounded-lg bg-slate-50 p-3">
                  <div className="text-xs font-semibold text-slate-700">
                    自动采集的低基数真实枚举画像（已自动排除隐私与高基数 ID 列）
                  </div>
                  <div className="mt-2 space-y-1.5 text-xs">
                    {t.enum_profiles.map((ep) => (
                      <div key={ep.column_name} className="flex flex-wrap items-center gap-1.5">
                        <code className="font-semibold text-brand-700">{ep.column_name}:</code>
                        {ep.top_values_json.slice(0, 6).map((v) => (
                          <span
                            key={v.value}
                            className="rounded bg-white px-2 py-0.5 text-slate-700 ring-1 ring-slate-200"
                          >
                            {v.value} ({Math.round(v.ratio * 100)}%)
                          </span>
                        ))}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          ))}
        </div>
      </section>

      <section className="space-y-3">
        <h2 className="text-lg font-semibold text-slate-900">L2 已索引业务语义模型</h2>
        <div className="grid grid-cols-1 gap-4">
          {models.map((m) => (
            <div key={m.id} className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between">
                <div>
                  <span className="font-mono text-base font-bold text-brand-700">{m.name}</span>
                  <span className="ml-2 text-xs text-slate-500">
                    物理主表: {m.source_schema}.{m.source_table}
                  </span>
                </div>
                <span className="rounded-full bg-brand-50 px-2.5 py-0.5 text-xs font-medium text-brand-700">
                  {m.status}
                </span>
              </div>
              <p className="mt-1 text-xs text-slate-600">{m.description}</p>
              <div className="mt-3 grid grid-cols-1 gap-2 md:grid-cols-2">
                {m.fields.map((f) => (
                  <div
                    key={`${f.field_type}-${f.name}`}
                    className="rounded-lg border border-slate-100 bg-slate-50 p-2.5 text-xs"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-slate-800">
                        {f.label} <code className="text-slate-500">({f.name})</code>
                      </span>
                      <span className="rounded bg-white px-1.5 py-0.5 text-[10px] uppercase text-slate-500 ring-1 ring-slate-200">
                        {f.field_type}
                      </span>
                    </div>
                    {f.synonyms_json.length > 0 && (
                      <div className="mt-1 text-[11px] text-slate-500">
                        同义词：{f.synonyms_json.join("、")}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
