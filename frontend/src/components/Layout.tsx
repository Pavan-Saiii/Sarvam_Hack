import type { ReactNode } from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  FileSpreadsheet,
  LayoutGrid,
  ListOrdered,
  Mic,
  RefreshCw,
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
  onRefresh?: () => void;
  isRecordingVoice?: boolean;
  children: ReactNode;
}

const NAV_ITEMS: Array<{
  id: NavTab;
  label: string;
  icon: typeof LayoutGrid;
}> = [
  {
    id: "dashboard",
    label: "Overview",
    icon: LayoutGrid,
  },
  {
    id: "transactions",
    label: "Ledger",
    icon: ListOrdered,
  },
  {
    id: "import",
    label: "Import",
    icon: FileSpreadsheet,
  },
  {
    id: "assistant",
    label: "Ask AI",
    icon: Sparkles,
  },
];

export function Layout({
  activeTab,
  onTabChange,
  displayBudget,
  onEditBudget,
  onQuickLog,
  onRefresh,
  isRecordingVoice = false,
  children,
}: LayoutProps) {
  const periodShort = displayBudget?.period === "month" ? "mo" : "wk";

  return (
    <div className="min-h-screen bg-[#09090B] text-zinc-100">
      {/* Skip link for keyboard navigation */}
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-full focus:bg-[#CCFF00] focus:px-4 focus:py-2 focus:text-xs focus:font-semibold focus:text-[#09090B] focus:outline-none focus-visible:ring-2 focus-visible:ring-white"
      >
        Skip to main content
      </a>

      {/* Minimal Top Header */}
      <header className="sticky top-0 z-30 border-b border-white/[0.06] bg-[#09090B]/85 backdrop-blur-xl">
        <div className="mx-auto flex h-16 max-w-5xl items-center justify-between gap-4 px-4 sm:px-6 lg:px-8">
          {/* Left: Wordmark + Local & Private indicator */}
          <div className="flex min-w-0 items-center gap-3.5">
            <motion.button
              type="button"
              whileHover={{ scale: 1.02 }}
              whileTap={{ scale: 0.97 }}
              onClick={() => onTabChange("dashboard")}
              className="group flex items-baseline gap-1.5 rounded-md focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00] focus-visible:ring-offset-2 focus-visible:ring-offset-[#09090B]"
            >
              <span
                className="font-editorial text-[26px] leading-none tracking-[-0.01em] text-white"
                translate="no"
              >
                Lekha
              </span>
            </motion.button>

            <span
              className="hidden h-3.5 w-px bg-white/[0.1] sm:inline-block"
              aria-hidden="true"
            />

            <span className="hidden items-center gap-2 sm:inline-flex">
              <span
                className="h-1.5 w-1.5 rounded-full bg-emerald-400"
                aria-hidden="true"
              />
              <span className="font-meta text-zinc-400">Local &amp; Private</span>
            </span>
          </div>

          {/* Right: Interactive Budget Pill + Subtle Refresh */}
          <div className="flex shrink-0 items-center gap-2">
            <motion.button
              type="button"
              whileHover={{ scale: 1.02 }}
              whileTap={{ scale: 0.97 }}
              onClick={onEditBudget}
              className="inline-flex h-9 items-center gap-2 rounded-full border border-white/[0.08] bg-[#121215] px-3.5 text-xs font-medium text-zinc-200 transition-colors duration-150 hover:border-white/[0.16] hover:bg-[#18181B] hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00] focus-visible:ring-offset-2 focus-visible:ring-offset-[#09090B]"
              aria-label="Edit budget limit"
            >
              <span className="font-meta hidden text-zinc-400 sm:inline">
                Budget
              </span>
              <span className="tabular-nums tracking-tight text-white">
                {displayBudget ? (
                  <>
                    {formatInr(displayBudget.spendLimit)}
                    <span className="font-normal text-zinc-400">
                      {" "}
                      / {periodShort}
                    </span>
                  </>
                ) : (
                  <span className="text-zinc-400">Set limit</span>
                )}
              </span>
            </motion.button>

            {onRefresh && (
              <motion.button
                type="button"
                whileHover={{ scale: 1.04 }}
                whileTap={{ scale: 0.94 }}
                onClick={onRefresh}
                className="flex h-9 w-9 items-center justify-center rounded-full border border-white/[0.08] bg-[#121215] text-zinc-400 transition-colors duration-150 hover:border-white/[0.16] hover:bg-[#18181B] hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00] focus-visible:ring-offset-2 focus-visible:ring-offset-[#09090B]"
                aria-label="Refresh dashboard data"
                title="Refresh"
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              </motion.button>
            )}
          </div>
        </div>
      </header>

      {/* Main Content with Smooth Page Transitions */}
      <div className="overflow-x-hidden pb-[calc(7rem+env(safe-area-inset-bottom))]">
        <main
          id="main-content"
          className="mx-auto max-w-5xl px-4 pt-6 sm:px-6 sm:pt-8 lg:px-8 lg:pt-10"
        >
          <AnimatePresence mode="wait">
            <motion.div
              key={activeTab}
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -6 }}
              transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
            >
              {children}
            </motion.div>
          </AnimatePresence>
        </main>
      </div>

      {/* Floating Bottom Dock with Sliding Pill Physics */}
      <nav
        aria-label="Primary navigation"
        className="fixed bottom-[max(1.25rem,env(safe-area-inset-bottom))] left-1/2 z-40 max-w-[calc(100vw-1.25rem)] -translate-x-1/2"
      >
        <div className="flex items-center gap-1 rounded-full border border-white/10 bg-zinc-900/80 p-1.5 backdrop-blur-xl shadow-2xl shadow-black/40">
          <div className="flex items-center gap-0.5 sm:gap-1">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active = activeTab === item.id;
              return (
                <motion.button
                  key={item.id}
                  type="button"
                  whileHover={{ scale: 1.03 }}
                  whileTap={{ scale: 0.96 }}
                  onClick={() => onTabChange(item.id)}
                  aria-current={active ? "page" : undefined}
                  aria-label={item.label}
                  className={`relative flex items-center gap-2 rounded-full px-3 py-2 text-xs font-medium transition-colors duration-150 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00] sm:px-4 ${
                    active ? "text-white" : "text-zinc-400 hover:text-zinc-100"
                  }`}
                >
                  {active && (
                    <motion.span
                      layoutId="dock-active-pill"
                      transition={{
                        type: "spring",
                        stiffness: 420,
                        damping: 32,
                      }}
                      className="absolute inset-0 -z-10 rounded-full bg-white/[0.1] border border-white/[0.08]"
                      aria-hidden="true"
                    />
                  )}
                  <Icon
                    className={`h-4 w-4 shrink-0 transition-colors duration-150 ${
                      active ? "text-[#CCFF00]" : "text-zinc-400"
                    }`}
                    strokeWidth={active ? 2 : 1.75}
                    aria-hidden="true"
                  />
                  <span className="hidden whitespace-nowrap sm:inline">
                    {item.label}
                  </span>
                </motion.button>
              );
            })}
          </div>

          {/* Hairline divider */}
          <span
            className="mx-1 h-5 w-px shrink-0 bg-white/10"
            aria-hidden="true"
          />

          {/* Tactile Electric Lime Voice Quick-Log CTA */}
          <motion.button
            type="button"
            whileHover={{ scale: 1.03 }}
            whileTap={{ scale: 0.96 }}
            onClick={onQuickLog}
            className="relative inline-flex shrink-0 items-center gap-1.5 rounded-full bg-[#CCFF00] px-3.5 py-2 text-xs font-semibold tracking-tight text-[#09090B] transition-colors duration-150 hover:bg-[#D9FF33] focus:outline-none focus-visible:ring-2 focus-visible:ring-white sm:px-4"
            aria-label="Voice Quick Log"
          >
            <span className="relative flex h-3.5 w-3.5 items-center justify-center">
              {isRecordingVoice && (
                <motion.span
                  aria-hidden="true"
                  className="absolute -inset-1.5 rounded-full bg-[#CCFF00]"
                  animate={{ scale: [1, 1.85], opacity: [0.65, 0] }}
                  transition={{
                    duration: 1.2,
                    repeat: Infinity,
                    ease: "easeOut",
                  }}
                />
              )}
              <Mic
                className="relative h-3.5 w-3.5 shrink-0 stroke-[2.25]"
                aria-hidden="true"
              />
            </span>
            <span className="whitespace-nowrap">Quick Log</span>
          </motion.button>
        </div>
      </nav>
    </div>
  );
}
