import type { ReactNode } from "react";
import {
  FileSpreadsheet,
  LayoutDashboard,
  ListOrdered,
  Mic,
  Pencil,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import type { BudgetPeriod } from "../lib/api";
import { formatInr } from "../lib/format";

export type NavTab = "dashboard" | "transactions" | "import" | "assistant";

export interface DisplayBudget {
  period: BudgetPeriod;
  spendLimit: string;
}

interface LayoutProps {
  activeTab: NavTab;
  onTabChange: (tab: NavTab) => void;
  displayBudget: DisplayBudget | null;
  onEditBudget: () => void;
  onQuickLog: () => void;
  children: ReactNode;
}

const NAV_ITEMS: Array<{
  id: NavTab;
  label: string;
  shortLabel: string;
  icon: typeof LayoutDashboard;
}> = [
  {
    id: "dashboard",
    label: "Dashboard",
    shortLabel: "Dashboard",
    icon: LayoutDashboard,
  },
  {
    id: "transactions",
    label: "Transactions",
    shortLabel: "Ledger",
    icon: ListOrdered,
  },
  {
    id: "import",
    label: "Import & Reconcile",
    shortLabel: "Reconcile",
    icon: FileSpreadsheet,
  },
  {
    id: "assistant",
    label: "AI Assistant",
    shortLabel: "Assistant",
    icon: Sparkles,
  },
];

export function Layout({
  activeTab,
  onTabChange,
  displayBudget,
  onEditBudget,
  onQuickLog,
  children,
}: LayoutProps) {
  return (
    <div className="min-h-screen bg-white text-[#09090B]">
      {/* Skip link for keyboard navigation */}
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-md focus:bg-[#09090B] focus:px-3 focus:py-2 focus:text-xs focus:font-medium focus:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-[#065F46] focus-visible:ring-offset-2"
      >
        Skip to main content
      </a>

      {/* Desktop Fixed Sidebar */}
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-60 flex-col border-r border-zinc-200 bg-[#FAFAFA] lg:flex">
        {/* Brand */}
        <div className="px-5 pb-4 pt-6">
          <div className="flex items-center gap-2.5">
            <div
              className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-[#09090B] text-xs font-semibold text-white"
              aria-hidden="true"
            >
              ₹
            </div>
            <div className="min-w-0">
              <p
                className="truncate text-sm font-semibold leading-none tracking-[-0.015em] text-[#09090B]"
                translate="no"
              >
                Lekha
              </p>
              <p className="mt-1 flex items-center gap-1 text-[11px] font-medium text-zinc-500">
                <ShieldCheck className="h-3 w-3 shrink-0" aria-hidden="true" />
                <span className="truncate">Private • Local DB</span>
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={onQuickLog}
            className="mt-5 flex w-full items-center justify-center gap-2 rounded-md bg-[#065F46] px-3.5 py-2 text-[13px] font-medium text-white transition-colors duration-150 hover:bg-[#064E3B] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#065F46] focus-visible:ring-offset-2"
          >
            <Mic className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>Quick Log</span>
          </button>
        </div>

        {/* Hairline */}
        <div className="mx-5 border-t border-zinc-200" />

        {/* Navigation */}
        <nav className="flex-1 space-y-0.5 px-3 py-4" aria-label="Primary">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = activeTab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onTabChange(item.id)}
                aria-current={active ? "page" : undefined}
                className={`relative flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-[13px] transition-colors duration-150 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#065F46] focus-visible:ring-offset-1 ${
                  active
                    ? "bg-zinc-200/60 font-medium text-[#09090B]"
                    : "font-normal text-zinc-600 hover:bg-zinc-100 hover:text-[#09090B]"
                }`}
              >
                {active && (
                  <span
                    className="absolute inset-y-1.5 left-0 w-0.5 rounded-full bg-[#065F46]"
                    aria-hidden="true"
                  />
                )}
                <Icon
                  className={`h-4 w-4 shrink-0 ${
                    active ? "text-[#065F46]" : "text-zinc-500"
                  }`}
                  strokeWidth={active ? 2 : 1.75}
                  aria-hidden="true"
                />
                <span className="truncate">{item.label}</span>
              </button>
            );
          })}
        </nav>

        {/* Budget Footer Block (Flat, Hairline Top) */}
        <div className="border-t border-zinc-200 px-5 py-4">
          <div className="flex items-center justify-between gap-2">
            <div className="min-w-0">
              <p className="text-[11px] font-medium text-zinc-500">
                Budget Limit
              </p>
              <p className="tabular-nums mt-0.5 truncate text-[13px] font-semibold tracking-[-0.01em] text-[#09090B]">
                {displayBudget ? (
                  <>
                    {formatInr(displayBudget.spendLimit)}
                    <span className="font-normal text-zinc-500">
                      {" "}
                      / {displayBudget.period}
                    </span>
                  </>
                ) : (
                  <span className="font-normal text-zinc-500">Not set</span>
                )}
              </p>
            </div>
            <button
              type="button"
              onClick={onEditBudget}
              className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-zinc-200 bg-white text-zinc-600 transition-colors duration-150 hover:border-zinc-300 hover:bg-zinc-50 hover:text-[#09090B] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#065F46] focus-visible:ring-offset-1"
              aria-label="Edit budget limit"
              title="Edit budget limit"
            >
              <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        </div>
      </aside>

      {/* Mobile Top Header */}
      <header className="sticky top-0 z-20 flex items-center justify-between border-b border-zinc-200 bg-white/95 px-4 py-3 backdrop-blur lg:hidden">
        <div className="flex min-w-0 items-center gap-2">
          <div
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-[#09090B] text-xs font-semibold text-white"
            aria-hidden="true"
          >
            ₹
          </div>
          <div className="min-w-0">
            <p
              className="truncate text-sm font-semibold leading-none tracking-[-0.015em] text-[#09090B]"
              translate="no"
            >
              Lekha
            </p>
            <p className="mt-0.5 truncate text-[10px] font-medium text-zinc-500">
              Private • Local DB
            </p>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <button
            type="button"
            onClick={onEditBudget}
            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-zinc-200 bg-white px-2.5 text-xs font-medium text-[#09090B] transition-colors duration-150 hover:bg-zinc-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#065F46]"
            aria-label="Edit budget limit"
          >
            <Pencil className="h-3 w-3 text-zinc-500" aria-hidden="true" />
            <span className="tabular-nums hidden sm:inline">
              {displayBudget
                ? `${formatInr(displayBudget.spendLimit)} / ${displayBudget.period}`
                : "Budget"}
            </span>
          </button>
          <button
            type="button"
            onClick={onQuickLog}
            className="inline-flex h-8 items-center gap-1.5 rounded-md bg-[#065F46] px-3 text-xs font-medium text-white transition-colors duration-150 hover:bg-[#064E3B] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#065F46] focus-visible:ring-offset-1"
          >
            <Mic className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Quick Log</span>
          </button>
        </div>
      </header>

      {/* Main Content */}
      <div className="overflow-x-hidden pb-[calc(4.5rem+env(safe-area-inset-bottom))] lg:pb-12 lg:pl-60">
        <main
          id="main-content"
          className="mx-auto max-w-5xl px-4 py-6 sm:px-6 lg:px-10 lg:py-9"
        >
          {children}
        </main>
      </div>

      {/* Mobile Bottom Navigation */}
      <nav
        className="fixed inset-x-0 bottom-0 z-30 border-t border-zinc-200 bg-white/95 pb-[env(safe-area-inset-bottom)] backdrop-blur lg:hidden"
        aria-label="Mobile navigation"
      >
        <div className="grid grid-cols-4">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = activeTab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onTabChange(item.id)}
                aria-current={active ? "page" : undefined}
                className={`flex flex-col items-center gap-1 py-2.5 text-[11px] font-medium transition-colors duration-150 focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#065F46] ${
                  active ? "text-[#065F46]" : "text-zinc-600"
                }`}
              >
                <Icon
                  className="h-4 w-4"
                  strokeWidth={active ? 2 : 1.75}
                  aria-hidden="true"
                />
                <span className="truncate">{item.shortLabel}</span>
              </button>
            );
          })}
        </div>
      </nav>
    </div>
  );
}
