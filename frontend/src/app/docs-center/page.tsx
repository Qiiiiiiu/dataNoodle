"use client";

import { useCallback, useEffect, useState } from "react";
import { CheckCircle, FileCode2, Plus, Table2 } from "lucide-react";
import { api, MetricDocDetail, MetricDocSummary } from "@/lib/api";

const SAMPLE_SQL = `SELECT
    dim_regions.region_name AS region,
    SUM(dwd_orders.pay_amount) AS net_gmv,
    COUNT(DISTINCT dwd_orders.order_id) AS valid_orders
FROM dwd_orders
LEFT JOIN dim_regions ON dwd_orders.region_id = dim_regions.region_id
WHERE dwd_orders.order_status IN ('PAID', 'COMPLETED')
  AND dwd_orders.is_test_user = FALSE
GROUP BY dim_regions.region_name`;

export default function DocsCenterPage() {
  const [docs, setDocs] = useState<MetricDocSummary[]>([]);
  const [selected, setSelected] = useState<MetricDocDetail | null>(null);
  const [docKey, setDocKey] = useState("sql:regional_net_gmv");
  const [title, setTitle] = useState("大区净成交额口径说明书");
  const [sqlInput, setSqlInput] = useState(SAMPLE_SQL);
  const [newSynonym, setNewSynonym] = useState("净流水");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const refreshList = useCallback(async () => {
    const list = await api.listDocs();
    setDocs(list);
  }, []);

  useEffect(() => {
    void refreshList();
  }, [refreshList]);

  const openDoc = async (key: string) => {
    const detail = await api.getDoc(key);
    setSelected(detail);
  };

  const handleGenerateSqlDoc = async () => {
    setBusy(true);
    setNotice(null);
    try {
      const detail = await api.generateSqlDoc({
        doc_key: docKey,
        title,
        sql: sqlInput,
        dialect: "duckdb",
      });
      setSelected(detail);
      setNotice(`已生成 ${detail.doc_key} (v${detail.version})`);
      await refreshList();
    } finally {
      setBusy(false);
    }
  };

  const handleGenerateTableDoc = async (tableName: string) => {
    setBusy(true);
    setNotice(null);
    try {
      const detail = await api.generateTableDoc(tableName);
      setSelected(detail);
      setNotice(`已生成表资产字典 ${detail.doc_key} (v${detail.version})`);
      await refreshList();
    } finally {
      setBusy(false);
    }
  };

  const handleCertify = async () => {
    if (!selected) return;
    setBusy(true);
    setNotice(null);
    try {
      const terms = newSynonym.trim()
        ? [
            {
              term: newSynonym.trim(),
              target_model: "fct_orders",
              target_field: "gmv",
              canonical_value: "gmv",
            },
          ]
        : [];
      await api.certifyDoc(selected.doc_key, terms);
      const refreshed = await api.getDoc(selected.doc_key);
      setSelected(refreshed);
      await refreshList();
      setNotice(
        `已认证发布 ${selected.doc_key}${
          terms.length ? `，并将「${terms[0].term}」热更新写入 L2 语义词典！` : ""
        }`
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">能力 3：数据口径文档中心</h1>
        <p className="mt-1 text-sm text-slate-500">
          SQLGlot AST 零幻觉解析 → 标准化口径说明书与变更 Diff → 审核认证一键反哺 L2 语义层
        </p>
      </div>

      {notice && (
        <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs text-emerald-800">
          {notice}
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="space-y-4 lg:col-span-5">
          <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
            <div className="flex items-center gap-1.5 text-sm font-semibold text-slate-800">
              <FileCode2 className="h-4 w-4 text-brand-600" />
              从 SQL 逆向生成口径说明书
            </div>
            <div className="mt-3 space-y-2">
              <input
                value={docKey}
                onChange={(e) => setDocKey(e.target.value)}
                placeholder="文档唯一 Key，如 sql:regional_net_gmv"
                className="w-full rounded-lg border border-slate-300 px-3 py-1.5 font-mono text-xs"
              />
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="口径标题"
                className="w-full rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
              />
              <textarea
                rows={6}
                value={sqlInput}
                onChange={(e) => setSqlInput(e.target.value)}
                className="w-full rounded-lg border border-slate-300 p-2.5 font-mono text-xs"
              />
              <button
                disabled={busy}
                onClick={() => void handleGenerateSqlDoc()}
                className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-brand-600 py-2 text-xs font-medium text-white hover:bg-brand-700 disabled:opacity-50"
              >
                <Plus className="h-3.5 w-3.5" />
                AST 解析并生成 / 更新版本
              </button>
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
            <div className="flex items-center gap-1.5 text-sm font-semibold text-slate-800">
              <Table2 className="h-4 w-4 text-emerald-600" />
              一键生成物理表资产字典
            </div>
            <div className="mt-2.5 flex flex-wrap gap-2">
              {["dwd_orders", "dim_regions", "dim_products", "dim_users"].map((t) => (
                <button
                  key={t}
                  disabled={busy}
                  onClick={() => void handleGenerateTableDoc(t)}
                  className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 font-mono text-xs text-slate-700 hover:border-brand-300 hover:bg-brand-50"
                >
                  {t}
                </button>
              ))}
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
            <div className="text-sm font-semibold text-slate-800">已生成文档库 ({docs.length})</div>
            <div className="mt-2 space-y-1.5">
              {docs.map((d) => (
                <button
                  key={d.doc_key}
                  onClick={() => void openDoc(d.doc_key)}
                  className={`flex w-full items-center justify-between rounded-lg border px-3 py-2 text-left text-xs ${
                    selected?.doc_key === d.doc_key
                      ? "border-brand-400 bg-brand-50"
                      : "border-slate-100 bg-slate-50 hover:bg-slate-100"
                  }`}
                >
                  <div className="min-w-0">
                    <div className="truncate font-semibold text-slate-800">{d.title}</div>
                    <div className="font-mono text-[10px] text-slate-500">
                      {d.doc_key} · v{d.version}
                    </div>
                  </div>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                      d.status === "certified"
                        ? "bg-emerald-100 text-emerald-700"
                        : "bg-amber-100 text-amber-700"
                    }`}
                  >
                    {d.status}
                  </span>
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="lg:col-span-7">
          {selected ? (
            <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
                <div>
                  <h2 className="text-base font-bold text-slate-900">{selected.title}</h2>
                  <div className="font-mono text-xs text-slate-500">
                    {selected.doc_key} · v{selected.version} · {selected.status}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <input
                    value={newSynonym}
                    onChange={(e) => setNewSynonym(e.target.value)}
                    placeholder="反哺词典同义词（可选）"
                    className="w-36 rounded-lg border border-slate-300 px-2.5 py-1 text-xs"
                  />
                  <button
                    disabled={busy}
                    onClick={() => void handleCertify()}
                    className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-700 disabled:opacity-50"
                  >
                    <CheckCircle className="h-3.5 w-3.5" />
                    认证并反哺 L2
                  </button>
                </div>
              </div>

              {selected.diff_from_previous && (
                <div className="rounded-lg border border-amber-200 bg-amber-50 p-3">
                  <div className="text-xs font-semibold text-amber-900">
                    与上一版本的口径变更 Diff：
                  </div>
                  <pre className="mt-1.5 overflow-x-auto font-mono text-[11px] text-amber-950">
                    {selected.diff_from_previous}
                  </pre>
                </div>
              )}

              <pre className="max-h-[600px] overflow-auto whitespace-pre-wrap rounded-xl bg-slate-50 p-4 font-mono text-xs leading-relaxed text-slate-800">
                {selected.markdown_content}
              </pre>
            </div>
          ) : (
            <div className="flex h-64 items-center justify-center rounded-xl border border-dashed border-slate-300 bg-white text-sm text-slate-400">
              在左侧选择或生成一份口径文档进行预览与认证
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
