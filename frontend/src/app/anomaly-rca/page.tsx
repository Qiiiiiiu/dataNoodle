import { Activity, ShieldAlert, TrendingDown } from "lucide-react";

export default function AnomalyRcaPage() {
  return (
    <div className="mx-auto max-w-4xl space-y-6 p-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">能力 4：异常指标自动归因分析</h1>
        <p className="mt-1 text-sm text-slate-500">
          Phase 4 即将交付：先排 L3 数据质量故障，再做确定性多维下钻归因（Adtributor / 贡献度拆解）
        </p>
      </div>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <div className="rounded-xl border border-slate-200 bg-white p-5">
          <ShieldAlert className="h-6 w-6 text-rose-500" />
          <h2 className="mt-3 text-sm font-bold text-slate-900">1. 先排“数”：质量故障定性</h2>
          <p className="mt-1 text-xs text-slate-600">
            联动 L3 Trust Gate 优先检查上游断流、延迟与主键重复，避免对脏数据做误导性业务复盘。
          </p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-5">
          <TrendingDown className="h-6 w-6 text-brand-600" />
          <h2 className="mt-3 text-sm font-bold text-slate-900">2. 再查“业”：多维下钻算法</h2>
          <p className="mt-1 text-xs text-slate-600">
            按大区、品类、渠道等维度合并下推聚合 SQL，精准计算可加指标贡献度与比率指标结构效应。
          </p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-5">
          <Activity className="h-6 w-6 text-emerald-600" />
          <h2 className="mt-3 text-sm font-bold text-slate-900">3. MCP 与归因报告交付</h2>
          <p className="mt-1 text-xs text-slate-600">
            自动输出结构化归因报告与瀑布图，并同步暴露标准 MCP Server 供外部 Agent 调用。
          </p>
        </div>
      </div>
    </div>
  );
}
