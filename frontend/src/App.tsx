import { useCallback, useEffect, useRef, useState } from "react";
import { MotionConfig } from "motion/react";
import { BudgetModal } from "./components/BudgetModal";
import { Layout, type DisplayBudget, type NavTab } from "./components/Layout";
import { QuickLogModal } from "./components/QuickLogModal";
import {
  ToastStack,
  type ToastItem,
  type ToastVariant,
} from "./components/ToastStack";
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
  const [isRecordingVoice, setIsRecordingVoice] = useState(false);
  const [budget, setBudget] = useState<BudgetSettings | null>(() =>
    loadCachedBudget(),
  );
  const [inferredBudget, setInferredBudget] = useState<DisplayBudget | null>(
    null,
  );
  const [refreshKey, setRefreshKey] = useState(0);
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const toastTimersRef = useRef<Map<string, number>>(new Map());

  const dismissToast = useCallback((id: string) => {
    const timer = toastTimersRef.current.get(id);
    if (timer !== undefined) {
      window.clearTimeout(timer);
      toastTimersRef.current.delete(id);
    }
    setToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const pushToast = useCallback(
    (message: string, variant: ToastVariant = "success") => {
      const id = `toast-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
      setToasts((prev) => [...prev.slice(-3), { id, message, variant }]);
      const timer = window.setTimeout(() => {
        dismissToast(id);
      }, variant === "error" ? 5500 : 3800);
      toastTimersRef.current.set(id, timer);
    },
    [dismissToast],
  );

  useEffect(() => {
    const timers = toastTimersRef.current;
    return () => {
      for (const timer of timers.values()) {
        window.clearTimeout(timer);
      }
      timers.clear();
    };
  }, []);

  const openQuickLog = useCallback((tab: "voice" | "manual" = "voice") => {
    setQuickLogTab(tab);
    setQuickLogOpen(true);
  }, []);

  const handleLogged = useCallback(
    (items: ExpenseResponse[]) => {
      setRefreshKey((k) => k + 1);
      const label =
        items.length === 1
          ? `Draft logged (${formatInr(items[0]?.amount)})`
          : `${items.length} drafts logged`;
      pushToast(label, "success");
    },
    [pushToast],
  );

  const handleBudgetSaved = useCallback(
    (updated: BudgetSettings) => {
      setBudget(updated);
      setInferredBudget(null);
      try {
        window.localStorage.setItem(
          BUDGET_STORAGE_KEY,
          JSON.stringify(updated),
        );
      } catch {
        // Ignore storage quota errors
      }
      setRefreshKey((k) => k + 1);
      pushToast(
        `Budget updated to ${formatInr(updated.spend_limit)} / ${updated.period}`,
        "success",
      );
    },
    [pushToast],
  );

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

  const handleDataChanged = useCallback(
    (toastMessage?: string, variant: ToastVariant = "success") => {
      setRefreshKey((k) => k + 1);
      if (toastMessage) {
        pushToast(toastMessage, variant);
      }
    },
    [pushToast],
  );

  const handleErrorToast = useCallback(
    (message: string) => {
      pushToast(message, "error");
    },
    [pushToast],
  );

  const handleChatAction = useCallback(
    (res: ChatResponse) => {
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
        pushToast(res.action_taken, "success");
      }
    },
    [pushToast],
  );

  const displayBudget: DisplayBudget | null = budget
    ? { period: budget.period, spendLimit: budget.spend_limit }
    : inferredBudget;

  return (
    <MotionConfig reducedMotion="user">
      <Layout
        activeTab={activeTab}
        onTabChange={setActiveTab}
        displayBudget={displayBudget}
        onEditBudget={() => setBudgetModalOpen(true)}
        onQuickLog={() => openQuickLog("voice")}
        onRefresh={handleRefresh}
        isRecordingVoice={isRecordingVoice}
      >
        {activeTab === "dashboard" && (
          <Dashboard
            refreshKey={refreshKey}
            budget={budget}
            onInferredBudget={handleInferredBudget}
            onQuickLog={() => openQuickLog("voice")}
            onErrorToast={handleErrorToast}
          />
        )}

        {activeTab === "transactions" && (
          <Transactions
            refreshKey={refreshKey}
            onOpenManualLog={() => openQuickLog("manual")}
            onDataChanged={handleDataChanged}
            onErrorToast={handleErrorToast}
          />
        )}

        {activeTab === "import" && (
          <ImportReconcile
            refreshKey={refreshKey}
            onDataChanged={handleDataChanged}
            onErrorToast={handleErrorToast}
          />
        )}

        {activeTab === "assistant" && (
          <Assistant
            onChatAction={handleChatAction}
            onErrorToast={handleErrorToast}
            onRecordingChange={setIsRecordingVoice}
          />
        )}
      </Layout>

      <QuickLogModal
        open={quickLogOpen}
        initialTab={quickLogTab}
        onClose={() => setQuickLogOpen(false)}
        onLogged={handleLogged}
        onRecordingChange={setIsRecordingVoice}
      />

      <BudgetModal
        open={budgetModalOpen}
        currentBudget={budget}
        fallbackBudget={inferredBudget}
        onClose={() => setBudgetModalOpen(false)}
        onSaved={handleBudgetSaved}
      />

      <ToastStack toasts={toasts} onDismiss={dismissToast} />
    </MotionConfig>
  );
}
