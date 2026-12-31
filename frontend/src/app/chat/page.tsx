"use client";

import { useState } from "react";
import { Send, ThumbsDown, ThumbsUp, ChevronDown, ChevronRight, Lock } from "lucide-react";
import { api, ChatAskResponse } from "@/lib/api";
import { EChartView } from "@/components/EChartView";
import { TrustBadge } from "@/components/TrustBadge";

interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
  response?: ChatAskResponse;
  feedback?: "up" | "down";
}

const SAMPLE_QUESTIONS = [
  "帮我看看最近 7 天华东大区各个品类的成交额和客单价，按成交额从高到低排",
  "把数码电子拉成按天的趋势看看",
  "把最近 7 天华东大区的订单明细拉出来，前 10 条",
  "最近 30 天各渠道的订单量和成交额对比",
];

export default function ChatPage() {
  const [sessionId] = useState(() => `web-${Date.now()}`);
  const [userRole, setUserRole] = useState("analyst");
  const [input, setInput] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loading, setLoading] = useState(false);
  const [openAudit, setOpenAudit] = useState<Record<string, boolean>>({});

  const ask = async (q: string) => {
    const trimmed = q.trim();
    if (!trimmed || loading) return;

    const userMsg: ChatMessage = { id: `u-${Date.now()}`, role: "user", text: trimmed };
    setMessages((prev) => [...prev, userMsg]);
    setInput("");
    setLoading(true);

    try {
      const res = await api.chatAsk({
        question: trimmed,
        session_id: sessionId,
        user_role: userRole,
      });
      setMessages((prev) => [
        ...prev,
        {
          id: `a-${Date.now()}`,
          role: "assistant",
          text: res.answer,
          response: res,
        },
      ]);
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        {
          id: `e-${Date.now()}`,
          role: "assistant",
          text: `请求失败：${err instanceof Error ? err.message : String(err)}`,
        },
      ]);
    } finally {
      setLoading(false);
    }
  };

  const sendFeedback = async (msgId: string, auditLogId: number, fb: "up" | "down") => {
    await api.chatFeedback({ audit_log_id: auditLogId, feedback: fb });
    setMessages((prev) => prev.map((m) => (m.id === msgId ? { ...m, feedback: fb } : m)));
  };

  return (
    <div className="flex h-screen flex-col">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-white px-6 py-4">
        <div>
          <h1 className="text-xl font-bold text-slate-900">能力 1：对话查数（Chat-to-BI）</h1>
          <p className="text-xs text-slate-500">
            语义编译优先 · L3 质量门禁护航 · 明细查询自动脱敏且不回传大模型
          </p>
        </div>
        <div className="flex items-center gap-2 text-xs">
          <span className="text-slate-500">当前演示角色：</span>
          <select
            value={userRole}
            onChange={(e) => setUserRole(e.target.value)}
            className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 font-medium text-slate-700"
          >
            <option value="analyst">analyst（普通分析师：手机号脱敏）</option>
            <option value="east_china_ops">east_china_ops（华东运营：行级 RLS 仅看华东）</option>
            <option value="admin">admin（管理员：无脱敏限制）</option>
          </select>
        </div>
      </header>

      <div className="flex-1 space-y-5 overflow-y-auto p-6">
        {messages.length === 0 && (
          <div className="mx-auto max-w-3xl rounded-2xl border border-dashed border-slate-300 bg-white p-8 text-center">
            <h2 className="text-base font-semibold text-slate-800">试试向 dataNoodle 提问</h2>
            <p className="mt-1 text-xs text-slate-500">
              如首次使用，可先前往左侧「元数据与质量门禁」依次点击 1→2→3 完成同步。
            </p>
            <div className="mt-5 flex flex-wrap justify-center gap-2">
              {SAMPLE_QUESTIONS.map((q) => (
                <button
                  key={q}
                  onClick={() => void ask(q)}
                  className="rounded-full border border-slate-200 bg-slate-50 px-3.5 py-1.5 text-xs text-slate-700 transition hover:border-brand-300 hover:bg-brand-50 hover:text-brand-700"
                >
                  {q}
                </button>
              ))}
            </div>
          </div>
        )}

        <div className="mx-auto max-w-4xl space-y-5">
          {messages.map((msg) => {
            if (msg.role === "user") {
              return (
                <div key={msg.id} className="flex justify-end">
                  <div className="max-w-2xl rounded-2xl rounded-br-sm bg-brand-600 px-4 py-2.5 text-sm text-white shadow-sm">
                    {msg.text}
                  </div>
                </div>
              );
            }

            const res = msg.response;
            const isAuditOpen = !!openAudit[msg.id];
            const chartOpt = res?.chart?.option;
            const showChart =
              res?.chart &&
              ["bar", "line", "bar_line"].includes(res.chart.chart_type) &&
              chartOpt &&
              Object.keys(chartOpt).length > 0;

            return (
              <div
                key={msg.id}
                className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
              >
                {res && (
                  <div className="mb-3 flex flex-wrap items-center gap-2 text-xs">
                    <TrustBadge status={res.trust_gate?.status} />
                    {res.mode && (
                      <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-slate-600">
                        mode: {res.mode}
                      </span>
                    )}
                    {res.cache_hit && (
                      <span className="rounded bg-sky-50 px-2 py-0.5 text-sky-700">命中缓存</span>
                    )}
                    {typeof res.elapsed_ms === "number" && (
                      <span className="text-slate-400">{res.elapsed_ms} ms</span>
                    )}
                    {res.masked_columns && res.masked_columns.length > 0 && (
                      <span className="inline-flex items-center gap-1 rounded bg-amber-50 px-2 py-0.5 text-amber-700">
                        <Lock className="h-3 w-3" /> 已脱敏: {res.masked_columns.join(", ")}
                      </span>
                    )}
                    {res.applied_rls && res.applied_rls.length > 0 && (
                      <span className="rounded bg-purple-50 px-2 py-0.5 text-purple-700">
                        RLS 生效
                      </span>
                    )}
                  </div>
                )}

                <div className="whitespace-pre-line text-sm leading-relaxed text-slate-800">
                  {msg.text}
                </div>

                {showChart && chartOpt && (
                  <div className="mt-4 rounded-xl border border-slate-100 bg-slate-50 p-3">
                    <EChartView option={chartOpt} height={280} />
                  </div>
                )}

                {res?.rows && res.rows.length > 0 && res.columns && (
                  <div className="mt-4 overflow-x-auto rounded-lg border border-slate-200">
                    <table className="min-w-full divide-y divide-slate-200 text-xs">
                      <thead className="bg-slate-50">
                        <tr>
                          {res.columns.map((c) => (
                            <th
                              key={c}
                              className="px-3 py-2 text-left font-semibold text-slate-600"
                            >
                              {c}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 bg-white">
                        {res.rows.slice(0, 20).map((row, idx) => (
                          <tr key={idx} className="hover:bg-slate-50">
                            {res.columns!.map((c) => (
                              <td key={c} className="whitespace-nowrap px-3 py-1.5 text-slate-700">
                                {String(row[c] ?? "")}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                {res && (
                  <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-3">
                    <button
                      onClick={() =>
                        setOpenAudit((prev) => ({ ...prev, [msg.id]: !prev[msg.id] }))
                      }
                      className="inline-flex items-center gap-1 text-xs font-medium text-brand-600 hover:text-brand-700"
                    >
                      {isAuditOpen ? (
                        <ChevronDown className="h-3.5 w-3.5" />
                      ) : (
                        <ChevronRight className="h-3.5 w-3.5" />
                      )}
                      查看透明审计（命中口径 / 编译 SQL / 两路召回 Trace）
                    </button>

                    {res.audit_log_id && (
                      <div className="flex items-center gap-1.5">
                        <button
                          onClick={() => void sendFeedback(msg.id, res.audit_log_id!, "up")}
                          className={`rounded p-1.5 ${
                            msg.feedback === "up"
                              ? "bg-emerald-100 text-emerald-700"
                              : "text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                          }`}
                          title="准确，沉淀为黄金样例"
                        >
                          <ThumbsUp className="h-3.5 w-3.5" />
                        </button>
                        <button
                          onClick={() => void sendFeedback(msg.id, res.audit_log_id!, "down")}
                          className={`rounded p-1.5 ${
                            msg.feedback === "down"
                              ? "bg-rose-100 text-rose-700"
                              : "text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                          }`}
                          title="有偏差，标记待纠错"
                        >
                          <ThumbsDown className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    )}
                  </div>
                )}

                {res && isAuditOpen && (
                  <div className="mt-3 space-y-3 rounded-xl bg-slate-900 p-4 text-xs text-slate-100">
                    {res.metrics_explained && res.metrics_explained.length > 0 && (
                      <div>
                        <div className="font-semibold text-emerald-400">命中认证指标口径：</div>
                        <ul className="mt-1 space-y-1 text-slate-300">
                          {res.metrics_explained.map((m) => (
                            <li key={m.name}>
                              • <strong>{m.label}</strong> ({m.name}): {m.description || m.expr}
                            </li>
                          ))}
                        </ul>
                      </div>
                    )}
                    {res.compiled_sql && (
                      <div>
                        <div className="font-semibold text-sky-400">
                          实际下推 SQL ({res.dialect})：
                        </div>
                        <pre className="mt-1 overflow-x-auto whitespace-pre-wrap font-mono text-[11px] text-slate-200">
                          {res.compiled_sql}
                        </pre>
                      </div>
                    )}
                    {res.retrieval_trace && (
                      <div>
                        <div className="font-semibold text-amber-400">两路混合召回 Trace：</div>
                        <pre className="mt-1 overflow-x-auto font-mono text-[11px] text-slate-300">
                          {JSON.stringify(res.retrieval_trace, null, 2)}
                        </pre>
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}
          {loading && (
            <div className="text-center text-xs text-slate-500">
              正在执行两路召回 → 质量门禁校验 → SQLGlot 编译 → 下推执行...
            </div>
          )}
        </div>
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          void ask(input);
        }}
        className="border-t border-slate-200 bg-white px-6 py-4"
      >
        <div className="mx-auto flex max-w-4xl gap-2">
          <input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="输入你的业务问题，例如：最近 7 天华东大区各个品类的成交额和客单价..."
            className="flex-1 rounded-xl border border-slate-300 px-4 py-2.5 text-sm outline-none focus:border-brand-500 focus:ring-2 focus:ring-brand-100"
          />
          <button
            type="submit"
            disabled={loading || !input.trim()}
            className="inline-flex items-center gap-1.5 rounded-xl bg-brand-600 px-5 py-2.5 text-sm font-medium text-white hover:bg-brand-700 disabled:opacity-50"
          >
            <Send className="h-4 w-4" />
            发送
          </button>
        </div>
      </form>
    </div>
  );
}
