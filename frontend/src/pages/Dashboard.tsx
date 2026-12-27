import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Info,
  Mic,
  RefreshCw,
  ShieldAlert,
  X,
} from "lucide-react";
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from "recharts";
import {
  ApiError,
  getAnalyticsSummary,
  getChatSummary,
  getNudges,
  type AnalyticsSummaryResponse,
  type BudgetPeriod,
  type BudgetSettings,
  type ChatSummaryResponse,
  type NudgeAlert,
} from "../lib/api";
import {
  decimalToNumber,
  formatInr,
  formatIstDate,
  formatMonthYear,
} from "../lib/format";
import type { DisplayBudget } from "../components/Layout";

// Restrained monochrome + forest-green ramp for category slices
const DONUT_COLORS = [
  "#065F46", // Deep forest green (primary accent)
  "#18181B", // Zinc 900
  "#52525B", // Zinc 600
  "#71717A", // Zinc 500
  "#A1A1AA", // Zinc 400
  "#047857", // Forest mid
  "#D4D4D8", // Zinc 300
  "#3F3F46", // Zinc 700
];

interface DashboardProps {
  refreshKey: number;
  budget: BudgetSettings | null;
  onInferredBudget: (inferred: DisplayBudget) => void;
  onQuickLog: () => void;
}

function getNudgeStyles(priority: number): {
  border: string;
  icon: typeof AlertCircle;
  iconColor: string;
  label: string;
  labelColor: string;
} {
  if (priority <= 1) {
    return {
      border: "border-l-rose-700",
      icon: ShieldAlert,
      iconColor: "text-rose-700",
      label: "Over budget",
      labelColor: "text-rose-700",
    };
  }
  if (priority === 2) {
    return {
      border: "border-l-amber-700",
      icon: AlertTriangle,
      iconColor: "text-amber-700",
      label: "Budget warning",
      labelColor: "text-amber-700",
    };
  }
  if (priority === 3) {
    return {
      border: "border-l-amber-600",
      icon: AlertCircle,
      iconColor: "text-amber-700",
      label: "Pending review",
      labelColor: "text-amber-700",
    };
  }
  if (priority === 4) {
    return {
      border: "border-l-zinc-400",
      icon: Info,
      iconColor: "text-zinc-600",
      label: "Reminder",
      labelColor: "text-zinc-600",
    };
  }
  return {
    border: "border-l-[#065F46]",
    icon: Info,
    iconColor: "text-[#065F46]",
    label: "Getting started",
    labelColor: "text-[#065F46]",
  };
}

interface ParsedReviewSection {
  key: "on_track" | "watch_out" | "next_step";
  label: string;
  text: string;
}

function parseReviewSections(review: string): ParsedReviewSection[] | null {
  const normalized = review
    .replace(/\r\n/g, "\n")
    .replace(/\*\*/g, "")
    .trim();

  const headerRegex =
    /(?:^|\n)\s*(?:[-*•]\s*)?(what went right|what went wrong|what to do|actionable tip|next step|1 actionable tip)\s*:\s*/gi;

  const matches = Array.from(normalized.matchAll(headerRegex));
  if (matches.length < 2) {
    return null;
  }

  const sections: ParsedReviewSection[] = [];
  for (let i = 0; i < matches.length; i++) {
    const match = matches[i];
    if (!match || match.index === undefined) continue;
    const rawHeader = (match[1] ?? "").toLowerCase();
    const contentStart = match.index + match[0].length;
    const nextMatch = matches[i + 1];
    const contentEnd =
      nextMatch && nextMatch.index !== undefined
        ? nextMatch.index
        : normalized.length;
    const text = normalized.slice(contentStart, contentEnd).trim();
    if (!text) continue;

    if (rawHeader.includes("right")) {
      sections.push({ key: "on_track", label: "On Track", text });
    } else if (rawHeader.includes("wrong")) {
      sections.push({ key: "watch_out", label: "Watch Out", text });
    } else {
      sections.push({ key: "next_step", label: "Next Step", text });
    }
  }

  return sections.length >= 2 ? sections : null;
}

function parseLimitFromNudges(alerts: NudgeAlert[]): string | null {
  for (const alert of alerts) {
    const match = alert.message.match(/Limit:\s*₹\s*([0-9,]+(?:\.\d{1,2})?)/i);
    if (match?.[1]) {
      return match[1].replace(/,/g, "");
    }
  }
  return null;
}

interface DonutDatum {
  category: string;
  value: number;
  rawTotal: string;
  share: number;
  color: string;
}

interface DonutTooltipProps {
  active?: boolean;
  payload?: Array<{ payload?: DonutDatum }>;
}

function DonutTooltip({ active, payload }: DonutTooltipProps) {
  const datum = payload?.[0]?.payload;
  if (!active || !datum) return null;
  return (
    <div className="rounded-md border border-zinc-200 bg-white px-2.5 py-1.5 text-xs shadow-sm">
      <div className="flex items-center gap-1.5">
        <span
          className="h-2 w-2 shrink-0 rounded-full"
          style={{ backgroundColor: datum.color }}
          aria-hidden="true"
        />
        <span className="font-medium text-zinc-700">{datum.category}</span>
      </div>
      <p className="tabular-nums mt-0.5 font-semibold text-[#09090B]">
        {formatInr(datum.rawTotal)}
        <span className="ml-1.5 font-normal text-zinc-500">
          {datum.share.toFixed(1)}%
        </span>
      </p>
    </div>
  );
}

export function Dashboard({
  refreshKey,
  budget,
  onInferredBudget,
  onQuickLog,
}: DashboardProps) {
  // Core endpoints: analytics + nudges
  const [analytics, setAnalytics] = useState<AnalyticsSummaryResponse | null>(
    null,
  );
  const [analyticsLoading, setAnalyticsLoading] = useState(true);
  const [analyticsError, setAnalyticsError] = useState<string | null>(null);

  const [nudges, setNudges] = useState<NudgeAlert[]>([]);
  const [dismissedNudges, setDismissedNudges] = useState<Set<string>>(
    () => new Set(),
  );
  const [nudgesError, setNudgesError] = useState<string | null>(null);

  // Independent AI review endpoint
  const [reviewPeriod, setReviewPeriod] = useState<BudgetPeriod>("month");
  const [chatSummary, setChatSummary] = useState<ChatSummaryResponse | null>(
    null,
  );
  const [summaryLoading, setSummaryLoading] = useState(true);
  const [summaryError, setSummaryError] = useState<string | null>(null);

  const [manualRefreshTick, setManualRefreshTick] = useState(0);

  const fetchCoreData = useCallback(async (signal: AbortSignal) => {
    setAnalyticsLoading(true);
    setAnalyticsError(null);
    setNudgesError(null);

    const [analyticsResult, nudgesResult] = await Promise.allSettled([
      getAnalyticsSummary({}, signal),
      getNudges(signal),
    ]);

    if (signal.aborted) return;

    if (analyticsResult.status === "fulfilled") {
      setAnalytics(analyticsResult.value);
    } else {
      const err = analyticsResult.reason;
      setAnalyticsError(
        err instanceof ApiError
          ? err.message
          : "Unable to load analytics summary. Ensure the API server is running and retry.",
      );
    }
    setAnalyticsLoading(false);

    if (nudgesResult.status === "fulfilled") {
      setNudges(nudgesResult.value.alerts);
    } else {
      const err = nudgesResult.reason;
      setNudgesError(
        err instanceof ApiError
          ? err.message
          : "Unable to load alerts. Retry to refresh.",
      );
    }
  }, []);

  const fetchReviewSummary = useCallback(
    async (period: BudgetPeriod, signal: AbortSignal) => {
      setSummaryLoading(true);
      setSummaryError(null);
      try {
        const result = await getChatSummary(period, signal);
        if (!signal.aborted) {
          setChatSummary(result);
        }
      } catch (err) {
        if (signal.aborted) return;
        setSummaryError(
          err instanceof ApiError
            ? err.message
            : "Unable to load AI period review. Retry in a moment.",
        );
      } finally {
        if (!signal.aborted) {
          setSummaryLoading(false);
        }
      }
    },
    [],
  );

  useEffect(() => {
    const controller = new AbortController();
    void fetchCoreData(controller.signal);
    return () => controller.abort();
  }, [fetchCoreData, refreshKey, manualRefreshTick]);

  useEffect(() => {
    const controller = new AbortController();
    void fetchReviewSummary(reviewPeriod, controller.signal);
    return () => controller.abort();
  }, [fetchReviewSummary, reviewPeriod, refreshKey, manualRefreshTick]);

  // Resolve configured budget limit without a GET /chat/settings/budget endpoint:
  // 1) authoritative PATCH response cached in state/localStorage,
  // 2) Limit text from /chat/nudges,
  // 3) sum(category_totals) + budget_variance from /chat/summary.
  const effectiveBudget = useMemo<DisplayBudget | null>(() => {
    if (budget) {
      return { period: budget.period, spendLimit: budget.spend_limit };
    }

    const nudgeLimit = parseLimitFromNudges(nudges);
    if (nudgeLimit) {
      return { period: "week", spendLimit: nudgeLimit };
    }

    if (chatSummary) {
      const variance = decimalToNumber(chatSummary.budget_variance);
      const periodTotal = chatSummary.category_totals.reduce(
        (sum, item) => sum + decimalToNumber(item.total),
        0,
      );
      const reconstructedLimit = periodTotal + variance;
      if (reconstructedLimit > 0 && Number.isFinite(reconstructedLimit)) {
        return {
          period: chatSummary.period,
          spendLimit: reconstructedLimit.toFixed(2),
        };
      }
    }

    return null;
  }, [budget, nudges, chatSummary]);

  useEffect(() => {
    if (!budget && effectiveBudget) {
      onInferredBudget(effectiveBudget);
    }
  }, [budget, effectiveBudget, onInferredBudget]);

  const visibleNudges = useMemo(
    () =>
      nudges.filter((n) => !dismissedNudges.has(`${n.type}:${n.message}`)),
    [nudges, dismissedNudges],
  );

  const categoryBreakdown = useMemo(() => {
    if (!analytics || analytics.category_breakdown.length === 0) {
      return { total: 0, items: [] as DonutDatum[] };
    }
    const rawItems = analytics.category_breakdown.slice(0, 8);
    const allTotal = analytics.category_breakdown.reduce(
      (sum, item) => sum + decimalToNumber(item.total),
      0,
    );

    const items: DonutDatum[] = rawItems.map((item, idx) => {
      const value = decimalToNumber(item.total);
      return {
        category: item.category,
        value,
        rawTotal: item.total,
        share: allTotal > 0 ? (value / allTotal) * 100 : 0,
        color: DONUT_COLORS[idx % DONUT_COLORS.length] ?? "#71717A",
      };
    });

    return { total: allTotal, items };
  }, [analytics]);

  const paymentSplit = useMemo(() => {
    if (!analytics) {
      return { upi: 0, cash: 0, unknown: 0, total: 0 };
    }
    const upi = decimalToNumber(analytics.upi_total);
    const cash = decimalToNumber(analytics.cash_total);
    const unknown = decimalToNumber(analytics.unknown_total);
    return { upi, cash, unknown, total: upi + cash + unknown };
  }, [analytics]);

  const isZeroExpenses = useMemo(() => {
    if (!analytics) return false;
    return (
      decimalToNumber(analytics.gross_spend) === 0 &&
      decimalToNumber(analytics.total_reimbursed) === 0 &&
      analytics.category_breakdown.length === 0
    );
  }, [analytics]);

  const budgetProgress = useMemo(() => {
    const varianceStr = chatSummary?.budget_variance ?? null;
    if (!varianceStr) {
      return null;
    }
    const variance = decimalToNumber(varianceStr);
    const isOver = variance < 0;
    const limitStr = effectiveBudget?.spendLimit ?? null;
    const limitNum = limitStr ? decimalToNumber(limitStr) : null;

    let percentUsed: number | null = null;
    let clampedBarWidth = 0;

    if (limitNum !== null && limitNum > 0) {
      const spent = Math.max(0, limitNum - variance);
      percentUsed = (spent / limitNum) * 100;
      clampedBarWidth = Math.min(100, Math.max(spent > 0 ? 2 : 0, percentUsed));
    }

    return {
      varianceStr,
      variance,
      isOver,
      limitStr,
      percentUsed,
      clampedBarWidth,
    };
  }, [chatSummary, effectiveBudget]);

  const parsedReviewSections = useMemo(() => {
    if (!chatSummary?.review) return null;
    return parseReviewSections(chatSummary.review);
  }, [chatSummary]);

  function handleDismissNudge(nudge: NudgeAlert) {
    setDismissedNudges((prev) => {
      const next = new Set(prev);
      next.add(`${nudge.type}:${nudge.message}`);
      return next;
    });
  }

  const periodLabel = analytics
    ? formatMonthYear(analytics.year, analytics.month)
    : "Current month";

  return (
    <div>
      {/* Page Header */}
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-zinc-200 pb-5">
        <div>
          <h1 className="text-2xl font-semibold tracking-[-0.025em] text-[#09090B]">
            Dashboard
          </h1>
          <p className="mt-1 text-sm text-zinc-600">{periodLabel} overview</p>
        </div>
        <button
          type="button"
          onClick={() => setManualRefreshTick((n) => n + 1)}
          disabled={analyticsLoading}
          className="inline-flex items-center gap-1.5 rounded-md border border-zinc-200 bg-white px-3 py-1.5 text-xs font-medium text-[#09090B] transition-colors duration-150 hover:border-zinc-300 hover:bg-zinc-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#065F46] focus-visible:ring-offset-1 disabled:opacity-60"
        >
          <RefreshCw
            className={`h-3.5 w-3.5 text-zinc-600 ${analyticsLoading ? "animate-spin" : ""}`}
            aria-hidden="true"
          />
          <span>{analyticsLoading ? "Refreshing…" : "Refresh"}</span>
        </button>
      </header>

      {/* Proactive Nudges (Flat Hairline-Divided Strip) */}
      {(visibleNudges.length > 0 || nudgesError) && (
        <section
          aria-label="Alerts"
          aria-live="polite"
          className="border-b border-zinc-200"
        >
          {nudgesError && (
            <div className="flex items-center gap-2 border-l-2 border-l-rose-700 py-3 pl-3 text-xs text-rose-700">
              <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>Could not load alerts: {nudgesError}</span>
            </div>
          )}
          <ul className="divide-y divide-zinc-100">
            {visibleNudges.map((nudge) => {
              const style = getNudgeStyles(nudge.priority);
              const Icon = style.icon;
              return (
                <li
                  key={`${nudge.type}:${nudge.message}`}
                  className={`flex items-center justify-between gap-3 border-l-2 py-2.5 pl-3 pr-1 text-[13px] ${style.border}`}
                >
                  <div className="flex min-w-0 items-center gap-2.5">
                    <Icon
                      className={`h-3.5 w-3.5 shrink-0 ${style.iconColor}`}
                      aria-hidden="true"
                    />
                    <p className="min-w-0 break-words leading-snug text-[#09090B]">
                      <span className={`font-medium ${style.labelColor}`}>
                        {style.label}:
                      </span>{" "}
                      {nudge.message}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => handleDismissNudge(nudge)}
                    className="shrink-0 rounded p-1 text-zinc-500 transition-colors duration-150 hover:bg-zinc-100 hover:text-[#09090B] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#065F46]"
                    aria-label={`Dismiss ${style.label} alert`}
                  >
                    <X className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
      )}

      {/* Analytics Error Banner */}
      {analyticsError && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-200 border-l-2 border-l-rose-700 py-3 pl-3 text-sm text-rose-800"
        >
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0 text-rose-700" aria-hidden="true" />
            <span>{analyticsError}</span>
          </div>
          <button
            type="button"
            onClick={() => setManualRefreshTick((n) => n + 1)}
            className="rounded-md border border-zinc-200 bg-white px-2.5 py-1 text-xs font-medium text-[#09090B] transition-colors duration-150 hover:bg-zinc-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#065F46]"
          >
            Retry
          </button>
        </div>
      )}

      {/* 1. Unified 4-KPI Metric Band (Hairline Divided, Zero Floating Cards) */}
      <section
        aria-label="Key metrics"
        className="grid grid-cols-1 divide-y divide-zinc-200 border-b border-zinc-200 sm:grid-cols-2 sm:divide-y-0 xl:grid-cols-4 xl:divide-x"
      >
        {analyticsLoading && !analytics ? (
          [0, 1, 2, 3].map((idx) => (
            <div
              key={idx}
              className={`animate-pulse py-6 ${idx === 0 ? "xl:pr-6" : idx === 3 ? "xl:pl-6" : "xl:px-6"} sm:px-4 sm:py-6 xl:px-6`}
            >
              <div className="h-3 w-20 rounded bg-zinc-100" />
              <div className="mt-3 h-7 w-32 rounded bg-zinc-100" />
              <div className="mt-2.5 h-3 w-24 rounded bg-zinc-100" />
            </div>
          ))
        ) : (
          <>
            {/* Net Spend */}
            <div className="py-6 sm:border-b sm:border-r sm:border-zinc-200 sm:pr-6 xl:border-b-0 xl:border-r-0 xl:pl-0 xl:pr-6">
              <p className="text-xs font-medium text-zinc-500">Net Spend</p>
              <p className="tabular-nums mt-2 text-[28px] font-semibold leading-none tracking-[-0.03em] text-[#09090B]">
                {analytics ? formatInr(analytics.net_spend) : "—"}
              </p>
              <p className="mt-2.5 text-xs text-zinc-600">
                After reimbursements &amp; refunds
              </p>
            </div>

            {/* Gross Spend */}
            <div className="py-6 sm:border-b sm:border-zinc-200 sm:pl-6 xl:border-b-0 xl:px-6">
              <p className="text-xs font-medium text-zinc-500">Gross Spend</p>
              <p className="tabular-nums mt-2 text-[28px] font-semibold leading-none tracking-[-0.03em] text-[#09090B]">
                {analytics ? formatInr(analytics.gross_spend) : "—"}
              </p>
              <p className="mt-2.5 text-xs text-zinc-600">
                Reimbursed{" "}
                <span className="tabular-nums font-medium text-[#09090B]">
                  {analytics ? formatInr(analytics.total_reimbursed) : "₹0.00"}
                </span>
              </p>
            </div>

            {/* Budget Remaining */}
            <div className="py-6 sm:border-r sm:border-zinc-200 sm:pr-6 xl:border-r-0 xl:px-6">
              <div className="flex items-baseline justify-between gap-2">
                <p className="text-xs font-medium text-zinc-500">
                  Budget Remaining
                </p>
                {budgetProgress?.percentUsed !== null &&
                  budgetProgress?.percentUsed !== undefined && (
                    <span
                      className={`tabular-nums text-[11px] font-medium ${
                        budgetProgress.isOver
                          ? "text-rose-700"
                          : budgetProgress.percentUsed >= 80
                            ? "text-amber-700"
                            : "text-[#065F46]"
                      }`}
                    >
                      {budgetProgress.percentUsed.toFixed(1)}%
                    </span>
                  )}
              </div>
              <p
                className={`tabular-nums mt-2 text-[28px] font-semibold leading-none tracking-[-0.03em] ${
                  budgetProgress?.isOver ? "text-rose-700" : "text-[#09090B]"
                }`}
              >
                {budgetProgress
                  ? formatInr(budgetProgress.varianceStr)
                  : summaryLoading
                    ? "—"
                    : effectiveBudget
                      ? formatInr(effectiveBudget.spendLimit)
                      : "—"}
              </p>
              <div className="mt-3">
                <div
                  className="h-1 w-full overflow-hidden rounded-full bg-zinc-200"
                  role="progressbar"
                  aria-valuenow={
                    budgetProgress?.percentUsed !== null &&
                    budgetProgress?.percentUsed !== undefined
                      ? Math.round(budgetProgress.percentUsed)
                      : 0
                  }
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-label="Budget used percentage"
                >
                  <div
                    className={`h-full rounded-full transition-[width] duration-300 ${
                      budgetProgress?.isOver
                        ? "bg-rose-700"
                        : (budgetProgress?.percentUsed ?? 0) >= 80
                          ? "bg-amber-600"
                          : "bg-[#065F46]"
                    }`}
                    style={{
                      width: `${
                        budgetProgress?.percentUsed !== null &&
                        budgetProgress?.percentUsed !== undefined
                          ? budgetProgress.clampedBarWidth
                          : 0
                      }%`,
                    }}
                  />
                </div>
                <p className="mt-1.5 text-xs text-zinc-600">
                  {budgetProgress?.percentUsed !== null &&
                  budgetProgress?.percentUsed !== undefined &&
                  budgetProgress.limitStr ? (
                    <>
                      <span className="tabular-nums">
                        {budgetProgress.percentUsed.toFixed(1)}%
                      </span>{" "}
                      of{" "}
                      <span className="tabular-nums">
                        {formatInr(budgetProgress.limitStr)}
                      </span>{" "}
                      used
                    </>
                  ) : summaryLoading ? (
                    "Calculating usage…"
                  ) : (
                    "Set limit in sidebar"
                  )}
                </p>
              </div>
            </div>

            {/* Verified Through */}
            <div className="py-6 sm:pl-6 xl:pl-6 xl:pr-0">
              <p className="text-xs font-medium text-zinc-500">
                Verified Through
              </p>
              {analytics?.verified_through ? (
                <>
                  <p className="tabular-nums mt-2 text-[22px] font-semibold leading-tight tracking-[-0.02em] text-[#09090B]">
                    {formatIstDate(analytics.verified_through)}
                  </p>
                  <p className="mt-2.5 text-xs text-zinc-600">
                    Latest bank statement date
                  </p>
                </>
              ) : (
                <>
                  <p className="mt-2 text-lg font-semibold leading-snug tracking-[-0.015em] text-[#09090B]">
                    No PDF imported yet
                  </p>
                  <p className="mt-2 text-xs text-zinc-600">
                    Import a statement to verify entries
                  </p>
                </>
              )}
            </div>
          </>
        )}
      </section>

      {/* Empty State CTA */}
      {isZeroExpenses && !analyticsLoading && (
        <div className="flex flex-wrap items-center justify-between gap-4 border-b border-zinc-200 py-5">
          <div>
            <h2 className="text-sm font-semibold text-[#09090B]">
              No expenses recorded for {periodLabel}
            </h2>
            <p className="mt-0.5 text-xs text-zinc-600">
              Add your first entry using voice or manual input.
            </p>
          </div>
          <button
            type="button"
            onClick={onQuickLog}
            className="inline-flex items-center gap-1.5 rounded-md bg-[#065F46] px-3.5 py-2 text-xs font-medium text-white transition-colors duration-150 hover:bg-[#064E3B] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#065F46] focus-visible:ring-offset-2"
          >
            <Mic className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Log First Expense</span>
          </button>
        </div>
      )}

      {/* 2. Asymmetric Middle Section (7 / 5 split, vertical hairline) */}
      <section className="grid grid-cols-1 border-b border-zinc-200 lg:grid-cols-12">
        {/* Left (7 cols) — Category Breakdown Donut + Full-width Un-truncated List */}
        <div className="py-7 lg:col-span-7 lg:pr-8">
          <h2 className="text-sm font-semibold tracking-[-0.01em] text-[#09090B]">
            Category Breakdown
          </h2>
          <p className="mt-0.5 text-xs text-zinc-600">
            Distribution of gross spend in {periodLabel}
          </p>

          {analyticsLoading && !analytics ? (
            <div className="mt-6 flex flex-col gap-6 sm:flex-row sm:items-center">
              <div className="h-40 w-40 shrink-0 animate-pulse rounded-full border-[18px] border-zinc-100" />
              <div className="flex-1 space-y-3">
                {[1, 2, 3].map((row) => (
                  <div
                    key={row}
                    className="h-5 w-full animate-pulse rounded bg-zinc-100"
                  />
                ))}
              </div>
            </div>
          ) : categoryBreakdown.items.length === 0 ? (
            <div className="mt-5 border-t border-zinc-100 py-8 text-xs text-zinc-500">
              No category data yet. Logged expenses appear here automatically.
            </div>
          ) : (
            <div className="mt-6 flex flex-col gap-6 sm:flex-row sm:items-center sm:gap-8">
              {/* Donut Ring */}
              <div className="relative h-44 w-44 shrink-0">
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie
                      data={categoryBreakdown.items}
                      dataKey="value"
                      nameKey="category"
                      cx="50%"
                      cy="50%"
                      innerRadius={58}
                      outerRadius={76}
                      paddingAngle={1.5}
                      strokeWidth={0}
                      isAnimationActive={false}
                    >
                      {categoryBreakdown.items.map((entry) => (
                        <Cell key={entry.category} fill={entry.color} />
                      ))}
                    </Pie>
                    <Tooltip content={<DonutTooltip />} />
                  </PieChart>
                </ResponsiveContainer>
                <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center text-center">
                  <span className="text-[10px] font-medium text-zinc-500">
                    Total
                  </span>
                  <span className="tabular-nums mt-0.5 text-xs font-semibold tracking-[-0.015em] text-[#09090B]">
                    {formatInr(analytics?.gross_spend)}
                  </span>
                </div>
              </div>

              {/* Crisp Ledger Breakdown List (ample width so names never truncate awkwardly) */}
              <ul className="min-w-0 flex-1 divide-y divide-zinc-100">
                {categoryBreakdown.items.map((item) => (
                  <li
                    key={item.category}
                    className="flex items-center justify-between gap-4 py-2.5 first:pt-0 last:pb-0"
                  >
                    <div className="flex min-w-0 items-center gap-2.5">
                      <span
                        className="h-2 w-2 shrink-0 rounded-full"
                        style={{ backgroundColor: item.color }}
                        aria-hidden="true"
                      />
                      <span className="break-words text-[13px] font-medium text-[#09090B]">
                        {item.category}
                      </span>
                    </div>
                    <div className="flex shrink-0 items-baseline gap-3">
                      <span className="tabular-nums text-xs text-zinc-500">
                        {item.share.toFixed(1)}%
                      </span>
                      <span className="tabular-nums min-w-[5.25rem] text-right text-[13px] font-semibold text-[#09090B]">
                        {formatInr(item.rawTotal)}
                      </span>
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>

        {/* Right (5 cols) — Minimal Payment Mode Bar & Ledger */}
        <div className="border-t border-zinc-200 py-7 lg:col-span-5 lg:border-l lg:border-t-0 lg:pl-8">
          <h2 className="text-sm font-semibold tracking-[-0.01em] text-[#09090B]">
            Payment Modes
          </h2>
          <p className="mt-0.5 text-xs text-zinc-600">
            Breakdown by how you paid
          </p>

          {analyticsLoading && !analytics ? (
            <div className="mt-6 space-y-4">
              <div className="h-2 w-full animate-pulse rounded-full bg-zinc-100" />
              <div className="space-y-3">
                {[1, 2, 3].map((row) => (
                  <div
                    key={row}
                    className="h-5 w-full animate-pulse rounded bg-zinc-100"
                  />
                ))}
              </div>
            </div>
          ) : paymentSplit.total === 0 ? (
            <div className="mt-5 border-t border-zinc-100 py-8 text-xs text-zinc-500">
              No payment data yet. UPI, cash, and card entries appear here.
            </div>
          ) : (
            <div className="mt-6">
              {/* Minimal Flat Segmented Bar */}
              <div className="flex h-2 w-full overflow-hidden rounded-full bg-zinc-100">
                {paymentSplit.upi > 0 && (
                  <div
                    className="h-full bg-[#065F46] transition-[width] duration-300"
                    style={{
                      width: `${(paymentSplit.upi / paymentSplit.total) * 100}%`,
                    }}
                    title={`UPI: ${formatInr(analytics?.upi_total)}`}
                  />
                )}
                {paymentSplit.cash > 0 && (
                  <div
                    className="h-full bg-[#09090B] transition-[width] duration-300"
                    style={{
                      width: `${(paymentSplit.cash / paymentSplit.total) * 100}%`,
                    }}
                    title={`Cash: ${formatInr(analytics?.cash_total)}`}
                  />
                )}
                {paymentSplit.unknown > 0 && (
                  <div
                    className="h-full bg-zinc-400 transition-[width] duration-300"
                    style={{
                      width: `${(paymentSplit.unknown / paymentSplit.total) * 100}%`,
                    }}
                    title={`Other: ${formatInr(analytics?.unknown_total)}`}
                  />
                )}
              </div>

              <ul className="mt-5 divide-y divide-zinc-100">
                {[
                  {
                    label: "UPI",
                    subtitle: "Bank & UPI transfers",
                    raw: analytics?.upi_total ?? "0.00",
                    num: paymentSplit.upi,
                    swatch: "bg-[#065F46]",
                  },
                  {
                    label: "Cash",
                    subtitle: "Cash wallet",
                    raw: analytics?.cash_total ?? "0.00",
                    num: paymentSplit.cash,
                    swatch: "bg-[#09090B]",
                  },
                  {
                    label: "Unknown",
                    subtitle: "Cards & other",
                    raw: analytics?.unknown_total ?? "0.00",
                    num: paymentSplit.unknown,
                    swatch: "bg-zinc-400",
                  },
                ].map((mode) => {
                  const pct =
                    paymentSplit.total > 0
                      ? (mode.num / paymentSplit.total) * 100
                      : 0;
                  return (
                    <li
                      key={mode.label}
                      className="flex items-center justify-between gap-3 py-2.5 first:pt-0 last:pb-0"
                    >
                      <div className="flex min-w-0 items-center gap-2.5">
                        <span
                          className={`h-2 w-2 shrink-0 rounded-full ${mode.swatch}`}
                          aria-hidden="true"
                        />
                        <div className="min-w-0">
                          <p className="text-[13px] font-medium leading-tight text-[#09090B]">
                            {mode.label}
                          </p>
                          <p className="text-[11px] text-zinc-500">
                            {mode.subtitle}
                          </p>
                        </div>
                      </div>
                      <div className="shrink-0 text-right">
                        <p className="tabular-nums text-[13px] font-semibold leading-tight text-[#09090B]">
                          {formatInr(mode.raw)}
                        </p>
                        <p className="tabular-nums text-[11px] text-zinc-500">
                          {pct.toFixed(1)}%
                        </p>
                      </div>
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
        </div>
      </section>

      {/* 3. AI Period Review (Flat Hairline-Divided Section) */}
      <section className="py-7" aria-label="AI Period Review">
        <div className="flex flex-wrap items-center justify-between gap-4 pb-4">
          <div>
            <h2 className="text-sm font-semibold tracking-[-0.01em] text-[#09090B]">
              AI Period Review
            </h2>
            <p className="mt-0.5 text-xs text-zinc-600">
              Powered by Sarvam-105B • Grounded in your ledger
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-4">
            {chatSummary && !summaryLoading && (
              <p className="text-xs text-zinc-600">
                Budget Variance{" "}
                <span
                  className={`tabular-nums ml-1 font-semibold ${
                    decimalToNumber(chatSummary.budget_variance) < 0
                      ? "text-rose-700"
                      : "text-[#065F46]"
                  }`}
                >
                  {decimalToNumber(chatSummary.budget_variance) > 0 ? "+" : ""}
                  {formatInr(chatSummary.budget_variance)}
                </span>
              </p>
            )}

            <div
              className="inline-flex rounded-md border border-zinc-200 bg-[#FAFAFA] p-0.5"
              role="group"
              aria-label="Review period"
            >
              {(["week", "month"] as const).map((period) => {
                const active = reviewPeriod === period;
                return (
                  <button
                    key={period}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setReviewPeriod(period)}
                    className={`rounded px-2.5 py-1 text-xs font-medium capitalize transition-colors duration-150 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#065F46] ${
                      active
                        ? "bg-white text-[#09090B] shadow-[0_1px_2px_rgba(0,0,0,0.06)]"
                        : "text-zinc-600 hover:text-[#09090B]"
                    }`}
                  >
                    {period}
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        <div className="border-t border-zinc-200">
          {summaryLoading ? (
            <div className="space-y-3 py-5" aria-live="polite">
              <p className="flex items-center gap-2 text-xs text-zinc-600">
                <RefreshCw
                  className="h-3.5 w-3.5 animate-spin text-[#065F46]"
                  aria-hidden="true"
                />
                Generating {reviewPeriod}ly review…
              </p>
              <div className="h-4 w-full animate-pulse rounded bg-zinc-100" />
              <div className="h-4 w-5/6 animate-pulse rounded bg-zinc-100" />
              <div className="h-4 w-2/3 animate-pulse rounded bg-zinc-100" />
            </div>
          ) : summaryError ? (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-3 py-4 text-xs text-rose-700"
            >
              <div className="flex items-center gap-2">
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{summaryError}</span>
              </div>
              <button
                type="button"
                onClick={() => setManualRefreshTick((n) => n + 1)}
                className="rounded-md border border-zinc-200 bg-white px-2.5 py-1 font-medium text-[#09090B] transition-colors duration-150 hover:bg-zinc-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#065F46]"
              >
                Retry
              </button>
            </div>
          ) : chatSummary ? (
            <div>
              {parsedReviewSections ? (
                <dl className="divide-y divide-zinc-200">
                  {parsedReviewSections.map((section) => {
                    const meta =
                      section.key === "on_track"
                        ? {
                            icon: CheckCircle2,
                            color: "text-[#065F46]",
                          }
                        : section.key === "watch_out"
                          ? {
                              icon: AlertTriangle,
                              color: "text-amber-700",
                            }
                          : {
                              icon: ArrowRight,
                              color: "text-[#09090B]",
                            };
                    const Icon = meta.icon;
                    return (
                      <div
                        key={section.key}
                        className="grid grid-cols-1 gap-1.5 py-4 sm:grid-cols-12 sm:items-baseline sm:gap-4"
                      >
                        <dt
                          className={`flex items-center gap-2 text-xs font-semibold sm:col-span-3 ${meta.color}`}
                        >
                          <Icon
                            className="h-3.5 w-3.5 shrink-0"
                            aria-hidden="true"
                          />
                          <span>{section.label}</span>
                        </dt>
                        <dd className="max-w-[72ch] text-sm leading-relaxed text-[#09090B] sm:col-span-9">
                          {section.text}
                        </dd>
                      </div>
                    );
                  })}
                </dl>
              ) : (
                <p className="max-w-[75ch] whitespace-pre-line py-4 text-sm leading-relaxed text-[#09090B]">
                  {chatSummary.review}
                </p>
              )}

              {/* Subtle Inline Top Expenses & Pending Draft Count */}
              {(chatSummary.top_expenses.length > 0 ||
                chatSummary.pending_drafts > 0) && (
                <div className="flex flex-wrap items-center justify-between gap-3 border-t border-zinc-100 pt-3.5 text-xs text-zinc-600">
                  {chatSummary.top_expenses.length > 0 ? (
                    <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
                      <span className="text-zinc-500">Top expenses:</span>
                      {chatSummary.top_expenses.slice(0, 3).map((item) => (
                        <span
                          key={item.id}
                          className="inline-flex items-baseline gap-1.5"
                        >
                          <span className="max-w-44 truncate font-medium text-[#09090B]">
                            {item.description || "Untitled"}
                          </span>
                          <span className="tabular-nums text-zinc-600">
                            {formatInr(item.amount)}
                          </span>
                        </span>
                      ))}
                    </div>
                  ) : (
                    <span />
                  )}
                  {chatSummary.pending_drafts > 0 && (
                    <span className="tabular-nums text-xs text-zinc-600">
                      {chatSummary.pending_drafts} pending{" "}
                      {chatSummary.pending_drafts === 1 ? "draft" : "drafts"}
                    </span>
                  )}
                </div>
              )}
            </div>
          ) : null}
        </div>
      </section>
    </div>
  );
}
