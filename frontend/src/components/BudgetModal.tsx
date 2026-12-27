import { useEffect, useState, type FormEvent } from "react";
import { AnimatePresence, motion } from "motion/react";
import { AlertCircle, Loader2, Target, X } from "lucide-react";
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
    <AnimatePresence>
      {open && (
        <motion.div
          key="budget-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.16 }}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="budget-modal-title"
          onClick={(e) => {
            if (e.target === e.currentTarget && !submitting) onClose();
          }}
        >
          <motion.div
            initial={{ opacity: 0, scale: 0.96, y: 10 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.96, y: 8 }}
            transition={{ type: "spring", stiffness: 420, damping: 32 }}
            className="overscroll-contain-modal w-full max-w-md rounded-3xl border border-white/10 bg-[#121215]"
          >
            <div className="flex items-center justify-between border-b border-white/[0.06] px-6 py-4">
              <div className="flex items-center gap-3">
                <div className="flex h-8 w-8 items-center justify-center rounded-full border border-white/10 bg-[#18181B] text-zinc-200">
                  <Target className="h-4 w-4" aria-hidden="true" />
                </div>
                <div>
                  <h2
                    id="budget-modal-title"
                    className="font-editorial text-xl tracking-tight text-white"
                  >
                    Edit budget
                  </h2>
                  <p className="text-xs text-zinc-400">
                    Updates proactive nudges and period variance
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={onClose}
                disabled={submitting}
                className="rounded-full p-1.5 text-zinc-400 transition-colors duration-150 hover:bg-white/10 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
                aria-label="Close budget modal"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>

            <form onSubmit={handleSubmit} className="space-y-5 px-6 py-5">
              <div>
                <span className="font-meta block text-zinc-400">
                  Budget period
                </span>
                <div className="mt-2 grid grid-cols-2 gap-1.5 rounded-full border border-white/[0.08] bg-[#18181B] p-1">
                  {(["week", "month"] as const).map((option) => {
                    const active = period === option;
                    return (
                      <button
                        key={option}
                        type="button"
                        aria-pressed={active}
                        onClick={() => setPeriod(option)}
                        className={`rounded-full px-3 py-2 text-xs font-medium transition-colors duration-150 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00] ${
                          active
                            ? "bg-white text-[#09090B]"
                            : "text-zinc-400 hover:text-white"
                        }`}
                      >
                        {option === "week"
                          ? "Weekly (7 days)"
                          : "Monthly (IST)"}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div>
                <label
                  htmlFor="budget-spend-limit"
                  className="font-meta block text-zinc-400"
                >
                  Spend limit (INR)
                </label>
                <div className="relative mt-2">
                  <span className="pointer-events-none absolute inset-y-0 left-0 flex items-center pl-3.5 text-sm font-medium text-zinc-400">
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
                    placeholder="5000.00"
                    className="tabular-nums w-full rounded-xl border border-white/10 bg-[#18181B] py-2.5 pl-8 pr-4 text-sm text-white placeholder:text-zinc-500 focus:border-[#CCFF00]/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]/30"
                  />
                </div>
                {(currentBudget || fallbackBudget) && (
                  <p className="mt-2 text-xs text-zinc-400">
                    Current limit:{" "}
                    <span className="tabular-nums font-medium text-zinc-200">
                      {formatInr(activeLimit)}
                    </span>{" "}
                    / {activePeriod}
                  </p>
                )}
              </div>

              {error && (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded-xl border border-[#FF5C5C]/30 bg-[#FF5C5C]/[0.08] px-3.5 py-2.5 text-xs text-[#FF5C5C]"
                >
                  <AlertCircle
                    className="mt-0.5 h-4 w-4 shrink-0"
                    aria-hidden="true"
                  />
                  <span>{error}</span>
                </div>
              )}

              <div className="flex items-center justify-end gap-2.5 pt-1">
                <button
                  type="button"
                  onClick={onClose}
                  disabled={submitting}
                  className="rounded-full border border-white/10 bg-[#18181B] px-4 py-2 text-xs font-medium text-zinc-300 transition-colors duration-150 hover:bg-white/10 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
                >
                  Cancel
                </button>
                <motion.button
                  type="submit"
                  whileHover={{ scale: 1.02 }}
                  whileTap={{ scale: 0.97 }}
                  disabled={submitting}
                  className="inline-flex items-center gap-2 rounded-full bg-[#CCFF00] px-5 py-2 text-xs font-semibold text-[#09090B] transition-colors duration-150 hover:bg-[#D9FF33] focus:outline-none focus-visible:ring-2 focus-visible:ring-white disabled:opacity-60"
                >
                  {submitting && (
                    <Loader2
                      className="h-3.5 w-3.5 animate-spin"
                      aria-hidden="true"
                    />
                  )}
                  {submitting ? "Saving…" : "Save Budget"}
                </motion.button>
              </div>
            </form>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
