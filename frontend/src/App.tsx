import { useCallback, useEffect, useState } from "react";
import { CheckCircle2, X } from "lucide-react";
import { BudgetModal } from "./components/BudgetModal";
import { Layout, type DisplayBudget, type NavTab } from "./components/Layout";
import { QuickLogModal } from "./components/QuickLogModal";
import type { BudgetSettings, ChatResponse, ExpenseResponse } from "./lib/api";
import { formatInr } from "./lib/format";
import { Assistant } from "./pages/Assistant";
import { Dashboard } from "./pages/Dashboard";
import { ImportReconcile } from "./pages/ImportReconcile";
import { Transactions } from "./pages/Transactions";

const BUDGET_STORAGE_KEY = "lekha_budget_settings_v1";

function loadCachedBudget(): BudgetSettings | null {
  try {
    const raw = window.localStorage.getItem(BUDGET_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<BudgetSettings>;
    if (
      (parsed.period === "week" || parsed.period === "month") &&
      typeof parsed.spend_limit === "string" &&
      typeof parsed.created_at === "string" &&
      typeof parsed.updated_at === "string"
    ) {
      return parsed as BudgetSettings;
    }
    return null;
  } catch {
    return null;
  }
}

export default function App() {
  const [activeTab, setActiveTab] = useState<NavTab>("dashboard");
  const [quickLogOpen, setQuickLogOpen] = useState(false);
  const [quickLogTab, setQuickLogTab] = useState<"voice" | "manual">("voice");
  const [budgetModalOpen, setBudgetModalOpen] = useState(false);
  const [budget, setBudget] = useState<BudgetSettings | null>(() =>
    loadCachedBudget(),
  );
  const [inferredBudget, setInferredBudget] = useState<DisplayBudget | null>(
    null,
  );
  const [refreshKey, setRefreshKey] = useState(0);
  const [toast, setToast] = useState<string | null>(null);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 4000);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const openQuickLog = useCallback((tab: "voice" | "manual" = "voice") => {
    setQuickLogTab(tab);
    setQuickLogOpen(true);
  }, []);

  const handleLogged = useCallback((items: ExpenseResponse[]) => {
    setRefreshKey((k) => k + 1);
    const label =
      items.length === 1
        ? `Logged ${formatInr(items[0]?.amount)} draft`
        : `Logged ${items.length} drafts`;
    setToast(label);
  }, []);

  const handleBudgetSaved = useCallback((updated: BudgetSettings) => {
    setBudget(updated);
    setInferredBudget(null);
    try {
      window.localStorage.setItem(BUDGET_STORAGE_KEY, JSON.stringify(updated));
    } catch {
      // Ignore storage quota errors
    }
    setRefreshKey((k) => k + 1);
    setToast(
      `Budget updated to ${formatInr(updated.spend_limit)} / ${updated.period}`,
    );
  }, []);

  const handleInferredBudget = useCallback((next: DisplayBudget) => {
    setInferredBudget((prev) => {
      if (
        prev &&
        prev.period === next.period &&
        prev.spendLimit === next.spendLimit
      ) {
        return prev;
      }
      return next;
    });
  }, []);

  const handleRefresh = useCallback(() => {
    setRefreshKey((k) => k + 1);
  }, []);

  const handleDataChanged = useCallback((toastMessage?: string) => {
    setRefreshKey((k) => k + 1);
    if (toastMessage) {
      setToast(toastMessage);
    }
  }, []);

  const handleChatAction = useCallback((res: ChatResponse) => {
    if (res.budget_snapshot) {
      const nowIso = new Date().toISOString();
      const updatedBudget: BudgetSettings = {
        period: res.budget_snapshot.period,
        spend_limit: res.budget_snapshot.spend_limit,
        created_at: nowIso,
        updated_at: nowIso,
      };
      setBudget(updatedBudget);
      setInferredBudget(null);
      try {
        window.localStorage.setItem(
          BUDGET_STORAGE_KEY,
          JSON.stringify(updatedBudget),
        );
      } catch {
        // Ignore storage quota errors
      }
    }
    setRefreshKey((k) => k + 1);
    if (res.action_taken) {
      setToast(res.action_taken);
    }
  }, []);

  const displayBudget: DisplayBudget | null = budget
    ? { period: budget.period, spendLimit: budget.spend_limit }
    : inferredBudget;

  return (
    <Layout
      activeTab={activeTab}
      onTabChange={setActiveTab}
      displayBudget={displayBudget}
      onEditBudget={() => setBudgetModalOpen(true)}
      onQuickLog={() => openQuickLog("voice")}
      onRefresh={handleRefresh}
    >
      {toast && (
        <div
          role="status"
          aria-live="polite"
          className="mb-5 flex items-center justify-between gap-3 rounded-full border border-emerald-400/25 bg-[#121215] px-4 py-2.5 text-xs font-medium text-zinc-100"
        >
          <div className="flex items-center gap-2">
            <CheckCircle2
              className="h-4 w-4 shrink-0 text-emerald-400"
              aria-hidden="true"
            />
            <span>{toast}</span>
          </div>
          <button
            type="button"
            onClick={() => setToast(null)}
            className="rounded-full p-1 text-zinc-400 transition-colors duration-150 hover:bg-white/10 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
            aria-label="Dismiss notification"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      )}

      {activeTab === "dashboard" && (
        <Dashboard
          refreshKey={refreshKey}
          budget={budget}
          onInferredBudget={handleInferredBudget}
          onQuickLog={() => openQuickLog("voice")}
        />
      )}

      {activeTab === "transactions" && (
        <Transactions
          refreshKey={refreshKey}
          onOpenManualLog={() => openQuickLog("manual")}
          onDataChanged={handleDataChanged}
        />
      )}

      {activeTab === "import" && (
        <ImportReconcile
          refreshKey={refreshKey}
          onDataChanged={handleDataChanged}
        />
      )}

      {activeTab === "assistant" && (
        <Assistant onChatAction={handleChatAction} />
      )}

      <QuickLogModal
        open={quickLogOpen}
        initialTab={quickLogTab}
        onClose={() => setQuickLogOpen(false)}
        onLogged={handleLogged}
      />

      <BudgetModal
        open={budgetModalOpen}
        currentBudget={budget}
        fallbackBudget={inferredBudget}
        onClose={() => setBudgetModalOpen(false)}
        onSaved={handleBudgetSaved}
      />
    </Layout>
  );
}
