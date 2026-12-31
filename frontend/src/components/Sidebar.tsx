"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Activity,
  BookOpen,
  Code2,
  Database,
  MessageSquareText,
  Sparkles,
} from "lucide-react";

const NAV_ITEMS = [
  { href: "/chat", label: "对话查数", sub: "Chat-to-BI", icon: MessageSquareText },
  { href: "/sql-copilot", label: "需求生成 SQL", sub: "Req-to-SQL", icon: Code2 },
  { href: "/docs-center", label: "数据口径文档", sub: "Auto Data Spec", icon: BookOpen },
  { href: "/anomaly-rca", label: "异常自动归因", sub: "Phase 4 预留", icon: Activity },
  { href: "/governance", label: "元数据与质量门禁", sub: "L1/L2/L3 Center", icon: Database },
];

export function Sidebar() {
  const pathname = usePathname();

  return (
    <aside className="flex h-screen w-64 shrink-0 flex-col border-r border-slate-200 bg-white">
      <div className="flex items-center gap-2.5 border-b border-slate-200 px-5 py-4">
        <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-brand-600 text-white shadow-sm">
          <Sparkles className="h-5 w-5" />
        </div>
        <div>
          <div className="text-base font-bold tracking-tight text-slate-900">dataNoodle</div>
          <div className="text-[11px] font-medium text-slate-500">AI Data Context & Quality</div>
        </div>
      </div>

      <nav className="flex-1 space-y-1 p-3">
        {NAV_ITEMS.map((item) => {
          const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
          const Icon = item.icon;
          return (
            <Link
              key={item.href}
              href={item.href}
              className={`flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm transition-colors ${
                active
                  ? "bg-brand-50 font-semibold text-brand-700"
                  : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
              }`}
            >
              <Icon className={`h-4 w-4 shrink-0 ${active ? "text-brand-600" : "text-slate-400"}`} />
              <div className="min-w-0">
                <div className="truncate leading-tight">{item.label}</div>
                <div className="truncate text-[11px] font-normal text-slate-400">{item.sub}</div>
              </div>
            </Link>
          );
        })}
      </nav>

      <div className="border-t border-slate-200 p-4 text-xs text-slate-500">
        <div className="font-medium text-slate-700">BYOL 轻量化模式</div>
        <div className="mt-1">DuckDB Mock + SQLite WAL</div>
      </div>
    </aside>
  );
}
