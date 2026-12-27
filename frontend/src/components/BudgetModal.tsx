import { useEffect, useState, type FormEvent } from "react";
import { X, Loader2, AlertCircle, Target } from "lucide-react";
import {
  ApiError,
  updateBudgetSettings,
  type BudgetPeriod,
  type BudgetSettings,
} from "../lib/api";
import { formatInr, normalizePositiveAmount } from "../lib/format";
import type { DisplayBudget } from "./Layout";

interface BudgetModalProps {
  open: boolean;
  currentBudget: BudgetSettings | null;
  fallbackBudget?: DisplayBudget | null;
  onClose: () => void;
  onSaved: (updated: BudgetSettings) => void;
}

export function BudgetModal({
  open,
  currentBudget,
  fallbackBudget = null,
  onClose,
  onSaved,
}: BudgetModalProps) {
  const activePeriod = currentBudget?.period ?? fallbackBudget?.period ?? "week";
  const activeLimit =
    currentBudget?.spend_limit ?? fallbackBudget?.spendLimit ?? "5000.00";

  const [period, setPeriod] = useState<BudgetPeriod>(activePeriod);
  const [spendLimit, setSpendLimit] = useState(activeLimit);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setPeriod(activePeriod);
      setSpendLimit(activeLimit);
      setError(null);
      setSubmitting(false);
    }
  }, [open, activePeriod, activeLimit]);

  useEffect(() => {
    if (!open) return;
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape" && !submitting) {
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, submitting, onClose]);

  if (!open) return null;

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);

    const normalized = normalizePositiveAmount(spendLimit);
    if (!normalized) {
      setError("Enter a valid positive INR amount (up to 2 decimal places).");
      return;
    }

    setSubmitting(true);
    try {
      const updated = await updateBudgetSettings({
        period,
        spend_limit: normalized,
      });
      onSaved(updated);
      onClose();
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Failed to update budget settings. Please try again.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4 backdrop-blur-[2px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="budget-modal-title"
      onClick={(e) => {
        if (e.target === e.currentTarget && !submitting) onClose();
      }}
    >
      <div className="overscroll-contain-modal w-full max-w-md rounded-lg border border-zinc-200 bg-white shadow-lg">
        <div className="flex items-center justify-between border-b border-slate-100 px-6 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-emerald-50 text-emerald-700">
              <Target className="h-4 w-4" />
            </div>
            <div>
              <h2
                id="budget-modal-title"
                className="text-base font-semibold text-slate-900"
              >
                Edit Budget
              </h2>
              <p className="text-xs text-slate-500">
                Updates proactive nudges and period variance
              </p>
            </div>
          </div>
            <button
              type="button"
              onClick={onClose}
              disabled={submitting}
              className="rounded-md p-1.5 text-zinc-500 transition-colors duration-150 hover:bg-zinc-100 hover:text-[#09090B] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#065F46]"
              aria-label="Close budget modal"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-5 px-6 py-5">
          <div>
            <label className="block text-xs font-medium text-slate-700">
              Budget period
            </label>
            <div className="mt-2 grid grid-cols-2 gap-2 rounded-xl bg-slate-100 p-1">
              {(["week", "month"] as const).map((option) => {
                const active = period === option;
                return (
                  <button
                    key={option}
                    type="button"
                    onClick={() => setPeriod(option)}
                    className={`rounded-lg px-3 py-2 text-sm font-medium capitalize transition-colors ${
                      active
                        ? "bg-white text-slate-900 shadow-xs"
                        : "text-slate-600 hover:text-slate-900"
                    }`}
                  >
                    {option === "week" ? "Weekly (7 days)" : "Monthly (IST)"}
                  </button>
                );
              })}
            </div>
          </div>

          <div>
            <label
              htmlFor="budget-spend-limit"
              className="block text-xs font-medium text-slate-700"
            >
              Spend limit (INR)
            </label>
            <div className="relative mt-2">
              <span className="pointer-events-none absolute inset-y-0 left-0 flex items-center pl-3.5 text-sm font-medium text-slate-500">
                ₹
              </span>
              <input
                id="budget-spend-limit"
                name="spend_limit"
                type="text"
                inputMode="decimal"
                autoComplete="off"
                spellCheck={false}
                value={spendLimit}
                onChange={(e) => setSpendLimit(e.target.value)}
                placeholder="5000.00…"
                className="tabular-nums w-full rounded-md border border-zinc-200 bg-white py-2 pl-8 pr-4 text-sm text-[#09090B] placeholder:text-zinc-400 focus:border-[#065F46] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#065F46]/25"
              />
            </div>
            {(currentBudget || fallbackBudget) && (
              <p className="mt-1.5 text-xs text-zinc-600">
                Current limit:{" "}
                <span className="tabular-nums font-medium text-[#09090B]">
                  {formatInr(activeLimit)}
                </span>{" "}
                / {activePeriod}
              </p>
            )}
          </div>

          {error && (
            <div className="flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          <div className="flex items-center justify-end gap-2.5 pt-1">
            <button
              type="button"
              onClick={onClose}
              disabled={submitting}
              className="rounded-lg border border-slate-200 bg-white px-4 py-2 text-sm font-medium text-slate-700 transition-colors hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="inline-flex items-center gap-2 rounded-md bg-[#065F46] px-4 py-2 text-sm font-medium text-white transition-colors duration-150 hover:bg-[#064E3B] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#065F46] focus-visible:ring-offset-2 disabled:opacity-60"
            >
              {submitting && (
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              )}
              {submitting ? "Saving…" : "Save Budget"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
