import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type FormEvent,
} from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  AlertCircle,
  ChevronDown,
  ChevronRight,
  Link2,
  Loader2,
  Pencil,
  Plus,
  Search,
  Split,
  Trash2,
  X,
} from "lucide-react";
import {
  ApiError,
  deleteExpense,
  getExpenses,
  linkReimbursement,
  updateExpense,
  type ExpenseResponse,
  type PaymentMode,
} from "../lib/api";
import {
  formatInr,
  formatIstDate,
  formatIstDateTime,
  normalizePositiveAmount,
} from "../lib/format";

type FilterPill =
  | "all"
  | "verified"
  | "draft"
  | "needs_review"
  | "upi"
  | "cash"
  | "split";

const FILTER_PILLS: Array<{ id: FilterPill; label: string }> = [
  { id: "all", label: "All" },
  { id: "verified", label: "Verified" },
  { id: "draft", label: "Draft" },
  { id: "needs_review", label: "Needs Review" },
  { id: "upi", label: "UPI" },
  { id: "cash", label: "Cash" },
  { id: "split", label: "Split" },
];

const CATEGORY_SUGGESTIONS = [
  "Food & Dining",
  "Groceries",
  "Transport",
  "Rent & Housing",
  "Utilities",
  "Shopping",
  "Health",
  "Entertainment",
  "Subscriptions",
  "Other",
];

const PAYBACK_TYPES = new Set(["reimbursement", "income", "refund"]);

/** Exact integer-paise arithmetic to avoid floating point drift when netting split bills. */
function decimalToPaise(value: string): bigint {
  const raw = value.trim();
  const match = raw.match(/^([+-])?(\d+)(?:\.(\d+))?$/);
  if (!match) return 0n;
  const sign = match[1] === "-" ? -1n : 1n;
  const intPart = BigInt(match[2] ?? "0");
  const decPart = BigInt(((match[3] ?? "") + "00").slice(0, 2));
  return sign * (intPart * 100n + decPart);
}

function paiseToDecimalString(paise: bigint): string {
  const sign = paise < 0n ? "-" : "";
  const abs = paise < 0n ? -paise : paise;
  const rupees = abs / 100n;
  const cents = String(abs % 100n).padStart(2, "0");
  return `${sign}${rupees.toString()}.${cents}`;
}

function formatPaymentMode(mode: PaymentMode): string {
  if (mode === "upi") return "UPI";
  if (mode === "cash") return "Cash";
  return "Other";
}

function getStatusMeta(status: ExpenseResponse["status"]): {
  label: string;
  dot: string;
  text: string;
} {
  if (status === "verified") {
    return {
      label: "Verified",
      dot: "bg-emerald-400",
      text: "text-emerald-300",
    };
  }
  if (status === "needs_review") {
    return {
      label: "Needs Review",
      dot: "bg-[#FF5C5C]",
      text: "text-[#FF5C5C]",
    };
  }
  return {
    label: "Draft",
    dot: "bg-amber-400",
    text: "text-amber-300",
  };
}

interface TransactionsProps {
  refreshKey: number;
  onOpenManualLog: () => void;
  onDataChanged: (toastMessage?: string) => void;
  onErrorToast?: (message: string) => void;
}

export function Transactions({
  refreshKey,
  onOpenManualLog,
  onDataChanged,
  onErrorToast,
}: TransactionsProps) {
  const [expenses, setExpenses] = useState<ExpenseResponse[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [localTick, setLocalTick] = useState(0);

  // Filters
  const [searchQuery, setSearchQuery] = useState("");
  const [activeFilter, setActiveFilter] = useState<FilterPill>("all");

  // Expanded split bills
  const [expandedSplits, setExpandedSplits] = useState<Set<string>>(
    () => new Set(),
  );

  // Delete inline confirmation
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [rowError, setRowError] = useState<string | null>(null);

  // Edit modal state
  const [editingExpense, setEditingExpense] = useState<ExpenseResponse | null>(
    null,
  );
  const [editAmount, setEditAmount] = useState("");
  const [editDescription, setEditDescription] = useState("");
  const [editCategory, setEditCategory] = useState("");
  const [editPaymentMode, setEditPaymentMode] = useState<PaymentMode>("upi");
  const [editIsSplit, setEditIsSplit] = useState(false);
  const [editSubmitting, setEditSubmitting] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);

  // Link-to-split modal state
  const [linkingChild, setLinkingChild] = useState<ExpenseResponse | null>(
    null,
  );
  const [linkingParentId, setLinkingParentId] = useState<string | null>(null);
  const [linkError, setLinkError] = useState<string | null>(null);

  const fetchExpenses = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const rows = await getExpenses({}, signal);
      if (!signal?.aborted) {
        setExpenses(rows);
      }
    } catch (err) {
      if (signal?.aborted) return;
      const msg =
        err instanceof ApiError
          ? err.message
          : "Unable to load transactions. Ensure the API server is running.";
      setError(msg);
      onErrorToast?.(msg);
    } finally {
      if (!signal?.aborted) {
        setLoading(false);
      }
    }
  }, [onErrorToast]);

  useEffect(() => {
    const controller = new AbortController();
    void fetchExpenses(controller.signal);
    return () => controller.abort();
  }, [fetchExpenses, refreshKey, localTick]);

  // Close modals on Escape
  useEffect(() => {
    if (!editingExpense && !linkingChild) return;
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      if (editingExpense && !editSubmitting) setEditingExpense(null);
      if (linkingChild && !linkingParentId) setLinkingChild(null);
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [editingExpense, editSubmitting, linkingChild, linkingParentId]);

  // Map linked child paybacks by parent_transaction_id
  const childrenByParentId = useMemo(() => {
    const map = new Map<string, ExpenseResponse[]>();
    for (const row of expenses) {
      if (!row.parent_transaction_id) continue;
      const list = map.get(row.parent_transaction_id) ?? [];
      list.push(row);
      map.set(row.parent_transaction_id, list);
    }
    return map;
  }, [expenses]);

  const splitParents = useMemo(
    () =>
      expenses.filter(
        (row) => row.is_split && row.transaction_type === "expense",
      ),
    [expenses],
  );

  const filteredExpenses = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return expenses.filter((row) => {
      if (activeFilter === "verified" && row.status !== "verified")
        return false;
      if (activeFilter === "draft" && row.status !== "draft") return false;
      if (activeFilter === "needs_review" && row.status !== "needs_review")
        return false;
      if (activeFilter === "upi" && row.payment_mode !== "upi") return false;
      if (activeFilter === "cash" && row.payment_mode !== "cash") return false;
      if (activeFilter === "split" && !row.is_split) return false;

      if (q) {
        const desc = (row.description || "").toLowerCase();
        const cat = (row.category || "").toLowerCase();
        if (!desc.includes(q) && !cat.includes(q)) return false;
      }
      return true;
    });
  }, [expenses, searchQuery, activeFilter]);

  function openEditModal(expense: ExpenseResponse) {
    setEditingExpense(expense);
    setEditAmount(expense.amount);
    setEditDescription(expense.description);
    setEditCategory(expense.category ?? "");
    setEditPaymentMode(expense.payment_mode);
    setEditIsSplit(expense.is_split);
    setEditError(null);
  }

  async function handleEditSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editingExpense) return;
    setEditError(null);

    const normalizedAmount = normalizePositiveAmount(editAmount);
    if (!normalizedAmount) {
      setEditError("Enter a valid positive INR amount (e.g., 250.00).");
      return;
    }

    setEditSubmitting(true);
    try {
      const updated = await updateExpense(editingExpense.id, {
        amount: normalizedAmount,
        description: editDescription.trim(),
        category: editCategory.trim() || null,
        payment_mode: editPaymentMode,
        is_split: editIsSplit,
      });
      setExpenses((prev) =>
        prev.map((row) => (row.id === updated.id ? updated : row)),
      );
      setEditingExpense(null);
      onDataChanged(`Updated ${formatInr(updated.amount)}`);
    } catch (err) {
      setEditError(
        err instanceof ApiError
          ? err.message
          : "Could not save changes. Please try again.",
      );
    } finally {
      setEditSubmitting(false);
    }
  }

  async function handleDeleteConfirmed(expense: ExpenseResponse) {
    setRowError(null);
    setDeletingId(expense.id);
    try {
      await deleteExpense(expense.id);
      setExpenses((prev) => prev.filter((row) => row.id !== expense.id));
      setConfirmDeleteId(null);
      onDataChanged(`Removed ${formatInr(expense.amount)}`);
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : "Failed to delete transaction. Please try again.";
      setRowError(msg);
      onErrorToast?.(msg);
    } finally {
      setDeletingId(null);
    }
  }

  async function handleLinkToParent(parent: ExpenseResponse) {
    if (!linkingChild) return;
    setLinkError(null);
    setLinkingParentId(parent.id);
    try {
      const updated = await linkReimbursement(linkingChild.id, parent.id);
      setExpenses((prev) =>
        prev.map((row) => (row.id === updated.id ? updated : row)),
      );
      setExpandedSplits((prev) => {
        const next = new Set(prev);
        next.add(parent.id);
        return next;
      });
      setLinkingChild(null);
      onDataChanged(
        `Linked ${formatInr(updated.amount)} payback to "${parent.description || "split bill"}"`,
      );
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : "Failed to link reimbursement. Please try again.";
      setLinkError(msg);
      onErrorToast?.(msg);
    } finally {
      setLinkingParentId(null);
    }
  }

  function toggleSplitExpanded(id: string) {
    setExpandedSplits((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  return (
    <div className="space-y-5">
      {/* Header */}
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="font-editorial text-4xl italic leading-none tracking-[-0.01em] text-white sm:text-5xl">
            Ledger.
          </h1>
          <p className="font-meta mt-2.5 text-zinc-400">
            {expenses.length} active{" "}
            {expenses.length === 1 ? "transaction" : "transactions"} • Exact INR
          </p>
        </div>

        <button
          type="button"
          onClick={onOpenManualLog}
          className="inline-flex items-center gap-1.5 rounded-full bg-[#CCFF00] px-4 py-2 text-xs font-semibold tracking-tight text-[#09090B] transition-[background-color,transform] duration-150 hover:bg-[#D9FF33] focus:outline-none focus-visible:ring-2 focus-visible:ring-white active:scale-[0.98]"
        >
          <Plus className="h-3.5 w-3.5 stroke-[2.5]" aria-hidden="true" />
          <span>Manual</span>
        </button>
      </header>

      {/* Filter Bar */}
      <section
        aria-label="Filter transactions"
        className="rounded-3xl border border-white/[0.08] bg-[#121215] p-4 sm:p-5"
      >
        <div className="flex flex-col gap-3.5 lg:flex-row lg:items-center lg:justify-between">
          <div className="relative flex-1 lg:max-w-sm">
            <Search
              className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-zinc-500"
              aria-hidden="true"
            />
            <label htmlFor="ledger-search" className="sr-only">
              Search description or category
            </label>
            <input
              id="ledger-search"
              name="ledger_search"
              type="search"
              autoComplete="off"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search description or category…"
              className="w-full rounded-full border border-white/[0.08] bg-[#18181B] py-2 pl-10 pr-4 text-xs text-white placeholder:text-zinc-500 focus:border-[#CCFF00]/50 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]/25"
            />
          </div>

          <div
            className="flex flex-wrap items-center gap-1.5"
            role="group"
            aria-label="Filter pills"
          >
            {FILTER_PILLS.map((pill) => {
              const active = activeFilter === pill.id;
              return (
                <button
                  key={pill.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setActiveFilter(pill.id)}
                  className={`rounded-full px-3 py-1.5 text-xs font-medium transition-colors duration-150 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00] ${
                    active
                      ? "bg-white text-[#09090B]"
                      : "border border-white/[0.08] bg-[#18181B] text-zinc-400 hover:border-white/[0.16] hover:text-zinc-100"
                  }`}
                >
                  {pill.label}
                </button>
              );
            })}
          </div>
        </div>
      </section>

      {/* Errors */}
      {(error || rowError) && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#FF5C5C]/30 bg-[#FF5C5C]/[0.08] px-4 py-3 text-xs text-zinc-100"
        >
          <div className="flex items-center gap-2">
            <AlertCircle
              className="h-4 w-4 shrink-0 text-[#FF5C5C]"
              aria-hidden="true"
            />
            <span>{error || rowError}</span>
          </div>
          {error ? (
            <button
              type="button"
              onClick={() => setLocalTick((n) => n + 1)}
              className="rounded-full border border-white/15 bg-[#18181B] px-3 py-1 font-medium text-white hover:bg-white/10 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
            >
              Retry
            </button>
          ) : (
            <button
              type="button"
              onClick={() => setRowError(null)}
              className="rounded-full p-1 text-zinc-400 hover:bg-white/10 hover:text-white"
              aria-label="Dismiss error"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          )}
        </div>
      )}

      {/* Ledger Table / List */}
      <section
        aria-label="Transactions list"
        className="overflow-hidden rounded-3xl border border-white/[0.08] bg-[#121215]"
      >
        {/* Desktop Column Header */}
        <div className="hidden grid-cols-12 items-center gap-4 border-b border-white/[0.06] px-6 py-3 md:grid">
          <span className="font-meta col-span-2 text-zinc-500">IST Date</span>
          <span className="font-meta col-span-4 text-zinc-500">
            Description
          </span>
          <span className="font-meta col-span-1 text-zinc-500">Mode</span>
          <span className="font-meta col-span-2 text-zinc-500">Status</span>
          <span className="font-meta col-span-2 text-right text-zinc-500">
            Amount
          </span>
          <span className="font-meta col-span-1 text-right text-zinc-500">
            Act
          </span>
        </div>

        {loading && expenses.length === 0 ? (
          <div className="divide-y divide-white/[0.06] px-6">
            {[1, 2, 3, 4, 5].map((n) => (
              <div key={n} className="py-4">
                <div className="flex items-center justify-between gap-4">
                  <div className="flex items-center gap-4">
                    <div className="skeleton-obsidian h-3.5 w-20 rounded" />
                    <div className="skeleton-obsidian h-4 w-44 rounded" />
                  </div>
                  <div className="skeleton-obsidian h-4 w-24 rounded" />
                </div>
              </div>
            ))}
          </div>
        ) : filteredExpenses.length === 0 ? (
          <div className="px-6 py-12 text-center">
            <p className="text-sm font-medium text-zinc-200">
              {expenses.length === 0
                ? "No transactions yet."
                : "No transactions match your filters."}
            </p>
            <p className="mt-1 text-xs text-zinc-400">
              {expenses.length === 0
                ? "Log a manual entry, speak a voice note, or import a statement PDF."
                : "Try clearing your search query or switching to All."}
            </p>
          </div>
        ) : (
          <ul className="divide-y divide-white/[0.06]">
            <AnimatePresence initial={false}>
            {filteredExpenses.map((row) => {
              const statusMeta = getStatusMeta(row.status);
              const isPayback = PAYBACK_TYPES.has(row.transaction_type);
              const linkedChildren = row.is_split
                ? (childrenByParentId.get(row.id) ?? [])
                : [];
              const hasChildren = linkedChildren.length > 0;
              const isExpanded = expandedSplits.has(row.id);

              let netPersonalPaise = decimalToPaise(row.amount);
              let reimbursedPaise = 0n;
              if (hasChildren) {
                for (const child of linkedChildren) {
                  reimbursedPaise += decimalToPaise(child.amount);
                }
                netPersonalPaise -= reimbursedPaise;
              }

              const isConfirmingDelete = confirmDeleteId === row.id;
              const isDeleting = deletingId === row.id;

              return (
                <motion.li
                  key={row.id}
                  layout
                  initial={{ opacity: 0, y: 6 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, x: -12 }}
                  transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
                  className="transition-colors hover:bg-white/[0.02]"
                >
                  <div className="grid grid-cols-1 gap-3 px-5 py-4 sm:px-6 md:grid-cols-12 md:items-center md:gap-4">
                    {/* IST Date */}
                    <div className="tabular-nums text-xs text-zinc-400 md:col-span-2">
                      {formatIstDate(row.occurred_at)}
                    </div>

                    {/* Description + Category + Split / Type tags */}
                    <div className="min-w-0 md:col-span-4">
                      <div className="flex flex-wrap items-center gap-2">
                        {hasChildren && (
                          <button
                            type="button"
                            onClick={() => toggleSplitExpanded(row.id)}
                            className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-md border border-white/[0.1] bg-[#18181B] text-zinc-400 transition-colors hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
                            aria-expanded={isExpanded}
                            aria-label={
                              isExpanded
                                ? "Collapse linked reimbursements"
                                : "Expand linked reimbursements"
                            }
                          >
                            {isExpanded ? (
                              <ChevronDown className="h-3 w-3" aria-hidden="true" />
                            ) : (
                              <ChevronRight className="h-3 w-3" aria-hidden="true" />
                            )}
                          </button>
                        )}
                        <p className="min-w-0 truncate text-sm font-medium text-white">
                          {row.description || "Untitled entry"}
                        </p>
                        {row.is_split && (
                          <span className="inline-flex items-center gap-1 rounded-full border border-amber-400/25 bg-amber-400/[0.08] px-2 py-0.5 text-[10px] font-medium text-amber-300">
                            <Split className="h-2.5 w-2.5" aria-hidden="true" />
                            Split
                          </span>
                        )}
                        {row.transaction_type !== "expense" && (
                          <span className="rounded-full border border-white/[0.1] bg-[#18181B] px-2 py-0.5 text-[10px] font-medium capitalize text-zinc-300">
                            {row.transaction_type}
                          </span>
                        )}
                      </div>

                      <div className="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-xs text-zinc-400">
                        <span>{row.category || "Uncategorized"}</span>
                        {hasChildren && (
                          <>
                            <span className="text-white/20" aria-hidden="true">
                              •
                            </span>
                            <button
                              type="button"
                              onClick={() => toggleSplitExpanded(row.id)}
                              className="tabular-nums text-emerald-300 hover:underline focus:outline-none focus-visible:ring-1 focus-visible:ring-[#CCFF00]"
                            >
                              Net {formatInr(paiseToDecimalString(netPersonalPaise))}{" "}
                              ({linkedChildren.length} linked)
                            </button>
                          </>
                        )}
                        {row.parent_transaction_id && (
                          <>
                            <span className="text-white/20" aria-hidden="true">
                              •
                            </span>
                            <span className="inline-flex items-center gap-1 text-emerald-300/90">
                              <Link2 className="h-3 w-3" aria-hidden="true" />
                              Linked payback
                            </span>
                          </>
                        )}
                      </div>
                    </div>

                    {/* Payment Mode */}
                    <div className="flex items-center gap-2 text-xs text-zinc-300 md:col-span-1">
                      <span>{formatPaymentMode(row.payment_mode)}</span>
                    </div>

                    {/* Status */}
                    <div className="flex items-center gap-1.5 text-xs md:col-span-2">
                      <span
                        className={`h-1.5 w-1.5 shrink-0 rounded-full ${statusMeta.dot}`}
                        aria-hidden="true"
                      />
                      <span className={statusMeta.text}>{statusMeta.label}</span>
                    </div>

                    {/* Amount */}
                    <div className="tabular-nums text-left text-sm font-semibold tracking-tight md:col-span-2 md:text-right">
                      <span
                        className={
                          isPayback ? "text-emerald-300" : "text-white"
                        }
                      >
                        {isPayback ? "+" : ""}
                        {formatInr(row.amount)}
                      </span>
                    </div>

                    {/* Actions */}
                    <div className="flex items-center justify-start gap-1 md:col-span-1 md:justify-end">
                      {isConfirmingDelete ? (
                        <div className="flex items-center gap-1">
                          <button
                            type="button"
                            disabled={isDeleting}
                            onClick={() => void handleDeleteConfirmed(row)}
                            className="rounded-full bg-[#FF5C5C] px-2.5 py-1 text-[10px] font-semibold text-[#09090B] transition-colors hover:bg-[#ff7373] focus:outline-none focus-visible:ring-2 focus-visible:ring-white disabled:opacity-50"
                          >
                            {isDeleting ? "…" : "Delete"}
                          </button>
                          <button
                            type="button"
                            disabled={isDeleting}
                            onClick={() => setConfirmDeleteId(null)}
                            className="rounded-full border border-white/15 px-2 py-1 text-[10px] font-medium text-zinc-300 hover:bg-white/10 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
                          >
                            No
                          </button>
                        </div>
                      ) : (
                        <>
                          {isPayback && !row.is_split && (
                            <button
                              type="button"
                              onClick={() => {
                                setLinkError(null);
                                setLinkingChild(row);
                              }}
                              className="flex h-7 w-7 items-center justify-center rounded-full text-zinc-400 transition-colors hover:bg-white/10 hover:text-[#CCFF00] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
                              aria-label="Link to split bill"
                              title="Link to Split"
                            >
                              <Link2 className="h-3.5 w-3.5" aria-hidden="true" />
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => openEditModal(row)}
                            className="flex h-7 w-7 items-center justify-center rounded-full text-zinc-400 transition-colors hover:bg-white/10 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
                            aria-label="Edit transaction"
                            title="Edit"
                          >
                            <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                          </button>
                          <button
                            type="button"
                            onClick={() => setConfirmDeleteId(row.id)}
                            className="flex h-7 w-7 items-center justify-center rounded-full text-zinc-400 transition-colors hover:bg-[#FF5C5C]/15 hover:text-[#FF5C5C] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
                            aria-label="Delete transaction"
                            title="Delete"
                          >
                            <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                          </button>
                        </>
                      )}
                    </div>
                  </div>

                  {/* Expanded Linked Reimbursements */}
                  <AnimatePresence initial={false}>
                    {hasChildren && isExpanded && (
                      <motion.div
                        initial={{ opacity: 0, height: 0 }}
                        animate={{ opacity: 1, height: "auto" }}
                        exit={{ opacity: 0, height: 0 }}
                        transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
                        className="overflow-hidden border-t border-white/[0.05] bg-[#18181B]/50"
                      >
                        <div className="px-6 py-3">
                          <div className="flex flex-wrap items-center justify-between gap-2 pb-2 text-[11px] text-zinc-400">
                            <span className="font-meta">Linked paybacks</span>
                            <span className="tabular-nums">
                              Gross {formatInr(row.amount)} − Reimbursed{" "}
                              {formatInr(paiseToDecimalString(reimbursedPaise))}{" "}
                              ={" "}
                              <span className="font-semibold text-white">
                                Net{" "}
                                {formatInr(
                                  paiseToDecimalString(netPersonalPaise),
                                )}
                              </span>
                            </span>
                          </div>
                          <ul className="divide-y divide-white/[0.05]">
                            {linkedChildren.map((child) => (
                              <li
                                key={child.id}
                                className="flex items-center justify-between gap-3 py-2 text-xs"
                              >
                                <div className="min-w-0">
                                  <p className="truncate font-medium text-zinc-200">
                                    {child.description || "Reimbursement"}
                                  </p>
                                  <p className="tabular-nums text-[11px] text-zinc-400">
                                    {formatIstDateTime(child.occurred_at)} IST
                                  </p>
                                </div>
                                <span className="tabular-nums shrink-0 font-semibold text-emerald-300">
                                  +{formatInr(child.amount)}
                                </span>
                              </li>
                            ))}
                          </ul>
                        </div>
                      </motion.div>
                    )}
                  </AnimatePresence>
                </motion.li>
              );
            })}
            </AnimatePresence>
          </ul>
        )}
      </section>

      {/* Edit Expense Modal */}
      <AnimatePresence>
      {editingExpense && (
        <motion.div
          key="edit-expense-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.16 }}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="edit-expense-title"
          onClick={(e) => {
            if (e.target === e.currentTarget && !editSubmitting) {
              setEditingExpense(null);
            }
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
              <div>
                <h2
                  id="edit-expense-title"
                  className="font-editorial text-2xl tracking-tight text-white"
                >
                  Edit transaction
                </h2>
                <p className="font-meta mt-0.5 text-zinc-400">
                  {formatIstDateTime(editingExpense.occurred_at)} IST
                </p>
              </div>
              <button
                type="button"
                disabled={editSubmitting}
                onClick={() => setEditingExpense(null)}
                className="rounded-full p-1.5 text-zinc-400 transition-colors hover:bg-white/10 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
                aria-label="Close edit modal"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>

            <form onSubmit={handleEditSubmit} className="space-y-4 px-6 py-5">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label
                    htmlFor="edit-amount"
                    className="font-meta block text-zinc-400"
                  >
                    Amount (INR)
                  </label>
                  <div className="relative mt-1.5">
                    <span className="pointer-events-none absolute inset-y-0 left-0 flex items-center pl-3.5 text-sm text-zinc-400">
                      ₹
                    </span>
                    <input
                      id="edit-amount"
                      name="amount"
                      type="text"
                      inputMode="decimal"
                      autoComplete="off"
                      spellCheck={false}
                      value={editAmount}
                      onChange={(e) => setEditAmount(e.target.value)}
                      className="tabular-nums w-full rounded-xl border border-white/10 bg-[#18181B] py-2.5 pl-8 pr-3 text-sm text-white focus:border-[#CCFF00]/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]/30"
                    />
                  </div>
                </div>

                <div>
                  <label
                    htmlFor="edit-mode"
                    className="font-meta block text-zinc-400"
                  >
                    Payment Mode
                  </label>
                  <select
                    id="edit-mode"
                    name="payment_mode"
                    value={editPaymentMode}
                    onChange={(e) =>
                      setEditPaymentMode(e.target.value as PaymentMode)
                    }
                    className="mt-1.5 w-full rounded-xl border border-white/10 bg-[#18181B] px-3 py-2.5 text-sm text-white focus:border-[#CCFF00]/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]/30"
                  >
                    <option value="upi">UPI</option>
                    <option value="cash">Cash</option>
                    <option value="unknown">Other</option>
                  </select>
                </div>
              </div>

              <div>
                <label
                  htmlFor="edit-description"
                  className="font-meta block text-zinc-400"
                >
                  Description
                </label>
                <input
                  id="edit-description"
                  name="description"
                  type="text"
                  autoComplete="off"
                  value={editDescription}
                  onChange={(e) => setEditDescription(e.target.value)}
                  className="mt-1.5 w-full rounded-xl border border-white/10 bg-[#18181B] px-3 py-2.5 text-sm text-white focus:border-[#CCFF00]/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]/30"
                />
              </div>

              <div>
                <label
                  htmlFor="edit-category"
                  className="font-meta block text-zinc-400"
                >
                  Category
                </label>
                <input
                  id="edit-category"
                  name="category"
                  type="text"
                  autoComplete="off"
                  list="ledger-category-options"
                  maxLength={100}
                  value={editCategory}
                  onChange={(e) => setEditCategory(e.target.value)}
                  placeholder="Uncategorized…"
                  className="mt-1.5 w-full rounded-xl border border-white/10 bg-[#18181B] px-3 py-2.5 text-sm text-white placeholder:text-zinc-500 focus:border-[#CCFF00]/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]/30"
                />
                <datalist id="ledger-category-options">
                  {CATEGORY_SUGGESTIONS.map((item) => (
                    <option key={item} value={item} />
                  ))}
                </datalist>
              </div>

              <label className="flex cursor-pointer items-center justify-between rounded-2xl border border-white/[0.08] bg-[#18181B] px-4 py-3">
                <div>
                  <p className="text-sm font-medium text-white">Split Bill</p>
                  <p className="text-xs text-zinc-400">
                    Allow linking friend reimbursements to this bill
                  </p>
                </div>
                <input
                  type="checkbox"
                  checked={editIsSplit}
                  onChange={(e) => setEditIsSplit(e.target.checked)}
                  className="h-4 w-4 rounded border-white/20 bg-[#121215] accent-[#CCFF00] focus:ring-[#CCFF00]"
                />
              </label>

              {editError && (
                <p
                  role="alert"
                  className="flex items-center gap-2 rounded-xl border border-[#FF5C5C]/30 bg-[#FF5C5C]/[0.08] px-3.5 py-2.5 text-xs text-[#FF5C5C]"
                >
                  <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{editError}</span>
                </p>
              )}

              <div className="flex items-center justify-end gap-2 pt-1">
                <button
                  type="button"
                  disabled={editSubmitting}
                  onClick={() => setEditingExpense(null)}
                  className="rounded-full border border-white/15 bg-transparent px-4 py-2 text-xs font-medium text-zinc-300 transition-colors hover:bg-white/[0.06] hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={editSubmitting}
                  className="inline-flex items-center gap-2 rounded-full bg-[#CCFF00] px-4 py-2 text-xs font-semibold text-[#09090B] transition-colors hover:bg-[#D9FF33] focus:outline-none focus-visible:ring-2 focus-visible:ring-white disabled:opacity-60"
                >
                  {editSubmitting && (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  )}
                  <span>{editSubmitting ? "Saving…" : "Save Changes"}</span>
                </button>
              </div>
            </form>
          </motion.div>
        </motion.div>
      )}
      </AnimatePresence>

      {/* Link to Split Bill Modal */}
      <AnimatePresence>
      {linkingChild && (
        <motion.div
          key="link-split-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.16 }}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-labelledby="link-split-title"
          onClick={(e) => {
            if (e.target === e.currentTarget && !linkingParentId) {
              setLinkingChild(null);
            }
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
              <div className="min-w-0">
                <h2
                  id="link-split-title"
                  className="font-editorial text-2xl tracking-tight text-white"
                >
                  Link to split bill
                </h2>
                <p className="mt-0.5 truncate text-xs text-zinc-400">
                  Linking{" "}
                  <span className="tabular-nums font-medium text-emerald-300">
                    +{formatInr(linkingChild.amount)}
                  </span>{" "}
                  ({linkingChild.description || "Untitled"})
                </p>
              </div>
              <button
                type="button"
                disabled={Boolean(linkingParentId)}
                onClick={() => setLinkingChild(null)}
                className="rounded-full p-1.5 text-zinc-400 transition-colors hover:bg-white/10 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
                aria-label="Close link modal"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>

            <div className="max-h-80 overflow-y-auto px-6 py-5">
              {splitParents.filter((p) => p.id !== linkingChild.id).length ===
              0 ? (
                <p className="rounded-2xl border border-dashed border-white/[0.1] bg-[#18181B]/60 px-4 py-8 text-center text-xs text-zinc-400">
                  No split bills found yet. Mark an expense with{" "}
                  <span className="font-medium text-zinc-200">Split Bill</span>{" "}
                  first to link reimbursements.
                </p>
              ) : (
                <ul className="space-y-2">
                  {splitParents
                    .filter((parent) => parent.id !== linkingChild.id)
                    .map((parent) => {
                      const isLinking = linkingParentId === parent.id;
                      const isAlreadyLinked =
                        linkingChild.parent_transaction_id === parent.id;
                      return (
                        <li key={parent.id}>
                          <button
                            type="button"
                            disabled={Boolean(linkingParentId)}
                            onClick={() => void handleLinkToParent(parent)}
                            className={`flex w-full items-center justify-between gap-3 rounded-2xl border p-3.5 text-left transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00] disabled:opacity-60 ${
                              isAlreadyLinked
                                ? "border-emerald-400/40 bg-emerald-400/[0.08]"
                                : "border-white/[0.08] bg-[#18181B] hover:border-[#CCFF00]/50 hover:bg-white/[0.06]"
                            }`}
                          >
                            <div className="min-w-0">
                              <p className="truncate text-sm font-medium text-white">
                                {parent.description || "Untitled split bill"}
                              </p>
                              <p className="tabular-nums mt-0.5 text-xs text-zinc-400">
                                {formatIstDate(parent.occurred_at)} •{" "}
                                {parent.category || "Uncategorized"}
                              </p>
                            </div>
                            <div className="flex shrink-0 items-center gap-2">
                              <span className="tabular-nums text-sm font-semibold text-white">
                                {formatInr(parent.amount)}
                              </span>
                              {isLinking && (
                                <Loader2
                                  className="h-3.5 w-3.5 animate-spin text-[#CCFF00]"
                                  aria-hidden="true"
                                />
                              )}
                            </div>
                          </button>
                        </li>
                      );
                    })}
                </ul>
              )}

              {linkError && (
                <p
                  role="alert"
                  className="mt-4 flex items-center gap-2 rounded-xl border border-[#FF5C5C]/30 bg-[#FF5C5C]/[0.08] px-3.5 py-2.5 text-xs text-[#FF5C5C]"
                >
                  <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{linkError}</span>
                </p>
              )}
            </div>
          </motion.div>
        </motion.div>
      )}
      </AnimatePresence>
    </div>
  );
}
