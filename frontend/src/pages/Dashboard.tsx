import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AnimatePresence,
  motion,
  useSpring,
  useTransform,
} from "motion/react";
import {
  AlertCircle,
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  Info,
  Mic,
  ShieldAlert,
  X,
} from "lucide-react";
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

// Monochrome stone/zinc ramp for ranked category bars (keeps #CCFF00 strictly restrained)
const CATEGORY_BAR_SHADES = [
  "bg-zinc-100",
  "bg-zinc-300",
  "bg-zinc-400",
  "bg-zinc-500",
  "bg-zinc-600",
  "bg-zinc-600/80",
  "bg-zinc-700",
  "bg-zinc-700/80",
];

interface DashboardProps {
  refreshKey: number;
  budget: BudgetSettings | null;
  onInferredBudget: (inferred: DisplayBudget) => void;
  onQuickLog: () => void;
  onErrorToast?: (message: string) => void;
}

const SECTION_CONTAINER_VARIANTS = {
  hidden: { opacity: 0 },
  visible: {
    opacity: 1,
    transition: {
      staggerChildren: 0.06,
    },
  },
};

const SECTION_ITEM_VARIANTS = {
  hidden: { opacity: 0, y: 12 },
  visible: {
    opacity: 1,
    y: 0,
    transition: {
      duration: 0.32,
      ease: [0.22, 1, 0.36, 1] as const,
    },
  },
};

function AnimatedInrValue({ value }: { value: string }) {
  const numericTarget = decimalToNumber(value);
  const spring = useSpring(0, { stiffness: 75, damping: 20, mass: 0.7 });
  const display = useTransform(spring, (latest) =>
    formatInr(latest.toFixed(2)),
  );

  useEffect(() => {
    spring.set(numericTarget);
  }, [spring, numericTarget]);

  return <motion.span>{display}</motion.span>;
}

function getNudgeStyles(priority: number): {
  container: string;
  icon: typeof AlertCircle;
  iconColor: string;
  label: string;
  labelColor: string;
} {
  if (priority <= 1) {
    return {
      container: "border-[#FF5C5C]/30 bg-[#FF5C5C]/[0.08] text-zinc-100",
      icon: ShieldAlert,
      iconColor: "text-[#FF5C5C]",
      label: "Over budget",
      labelColor: "text-[#FF5C5C]",
    };
  }
  if (priority === 2) {
    return {
      container: "border-amber-400/25 bg-amber-400/[0.08] text-zinc-100",
      icon: AlertTriangle,
      iconColor: "text-amber-300",
      label: "Budget warning",
      labelColor: "text-amber-300",
    };
  }
  if (priority === 3) {
    return {
      container: "border-amber-400/20 bg-amber-400/[0.06] text-zinc-100",
      icon: AlertCircle,
      iconColor: "text-amber-300",
      label: "Pending review",
      labelColor: "text-amber-300",
    };
  }
  if (priority === 4) {
    return {
      container: "border-white/[0.1] bg-[#18181B] text-zinc-200",
      icon: Info,
      iconColor: "text-zinc-400",
      label: "Reminder",
      labelColor: "text-zinc-300",
    };
  }
  return {
    container: "border-white/[0.1] bg-[#18181B] text-zinc-200",
    icon: Info,
    iconColor: "text-zinc-300",
    label: "Getting started",
    labelColor: "text-zinc-200",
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

  // Match markers both at line starts and inline within a single paragraph
  const headerRegex =
    /(?:^|[\n\r]|\s+)(?:[-*•]\s*)?(what went right|what went wrong|what to do|1 actionable tip|one actionable tip|actionable tip|on track|watch out|next step)\s*:\s*/gi;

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

    if (rawHeader.includes("right") || rawHeader.includes("on track")) {
      sections.push({ key: "on_track", label: "On track", text });
    } else if (rawHeader.includes("wrong") || rawHeader.includes("watch out")) {
      sections.push({ key: "watch_out", label: "Watch out", text });
    } else {
      sections.push({ key: "next_step", label: "Next step", text });
    }
  }

  return sections.length >= 2 ? sections : null;
}

const NUDGE_INR_FORMATTER = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

function formatNudgeMessage(message: string): string {
  const formattedAmounts = message.replace(
    /₹\s*(-?[0-9,]+(?:\.\d+)?)/g,
    (fullMatch, rawNum: string) => {
      const parsed = Number(rawNum.replace(/,/g, ""));
      if (!Number.isFinite(parsed)) return fullMatch;
      return NUDGE_INR_FORMATTER.format(parsed);
    },
  );

  return formattedAmounts.replace(
    /(\d+)\s+draft expense\(es\)\s+need review\.?/gi,
    (_, countStr: string) => {
      const count = Number(countStr);
      return count === 1
        ? "1 draft expense needs review."
        : `${countStr} draft expenses need review.`;
    },
  );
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

function formatMonthOnly(year: number, month: number): string {
  const date = new Date(Date.UTC(year, month - 1, 15));
  return new Intl.DateTimeFormat("en-IN", {
    timeZone: "Asia/Kolkata",
    month: "long",
  }).format(date);
}

function formatShortIstDayMonth(isoString: string | null | undefined): string {
  if (!isoString) return "";
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat("en-IN", {
    timeZone: "Asia/Kolkata",
    day: "numeric",
    month: "short",
  }).format(date);
}

interface CategoryRow {
  category: string;
  value: number;
  rawTotal: string;
  share: number;
  relativeWidth: number;
  barClass: string;
}

export function Dashboard({
  refreshKey,
  budget,
  onInferredBudget,
  onQuickLog,
  onErrorToast,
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
      const msg =
        err instanceof ApiError
          ? err.message
          : "Unable to load analytics summary. Ensure the API server is running and retry.";
      setAnalyticsError(msg);
      onErrorToast?.(msg);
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
  }, [onErrorToast]);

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
      return { total: 0, items: [] as CategoryRow[] };
    }
    const rawItems = analytics.category_breakdown.slice(0, 8);
    const allTotal = analytics.category_breakdown.reduce(
      (sum, item) => sum + decimalToNumber(item.total),
      0,
    );
    const maxValue = Math.max(
      ...rawItems.map((item) => decimalToNumber(item.total)),
      1,
    );

    const items: CategoryRow[] = rawItems.map((item, idx) => {
      const value = decimalToNumber(item.total);
      return {
        category: item.category,
        value,
        rawTotal: item.total,
        share: allTotal > 0 ? (value / allTotal) * 100 : 0,
        relativeWidth: Math.max(4, (value / maxValue) * 100),
        barClass: CATEGORY_BAR_SHADES[idx] ?? "bg-zinc-700",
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
      clampedBarWidth = Math.min(100, Math.max(spent > 0 ? 3 : 0, percentUsed));
    }

    return {
      varianceStr,
      variance,
      absVarianceStr: Math.abs(variance).toFixed(2),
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

  const monthName = analytics
    ? formatMonthOnly(analytics.year, analytics.month)
    : new Intl.DateTimeFormat("en-IN", {
        timeZone: "Asia/Kolkata",
        month: "long",
      }).format(new Date());

  const periodLabel = analytics
    ? formatMonthYear(analytics.year, analytics.month)
    : monthName;

  const verifiedShortDate = analytics?.verified_through
    ? formatShortIstDayMonth(analytics.verified_through)
    : null;

  const budgetPeriodShort = effectiveBudget?.period === "month" ? "mo" : "wk";

  return (
    <motion.div
      variants={SECTION_CONTAINER_VARIANTS}
      initial="hidden"
      animate="visible"
      className="space-y-5"
    >
      {/* Slim Dismissible Nudge Strip */}
      {(visibleNudges.length > 0 || nudgesError) && (
        <section
          aria-label="Alerts"
          aria-live="polite"
          className="space-y-2"
        >
          {nudgesError && (
            <div className="flex items-center gap-2.5 rounded-full border border-[#FF5C5C]/30 bg-[#FF5C5C]/[0.08] px-4 py-2 text-xs text-[#FF5C5C]">
              <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span className="min-w-0 break-words">
                Could not load alerts: {nudgesError}
              </span>
            </div>
          )}
          <AnimatePresence initial={false}>
            {visibleNudges.map((nudge) => {
              const style = getNudgeStyles(nudge.priority);
              const Icon = style.icon;
              return (
                <motion.div
                  key={`${nudge.type}:${nudge.message}`}
                  layout
                  initial={{ opacity: 0, y: -6, height: 0 }}
                  animate={{ opacity: 1, y: 0, height: "auto" }}
                  exit={{ opacity: 0, x: 18, height: 0, marginTop: 0 }}
                  transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
                  className="overflow-hidden"
                >
                  <div
                    className={`flex items-center justify-between gap-3 rounded-2xl border px-4 py-2.5 text-xs sm:rounded-full ${style.container}`}
                  >
                    <div className="flex min-w-0 items-center gap-2.5">
                      <Icon
                        className={`h-3.5 w-3.5 shrink-0 ${style.iconColor}`}
                        aria-hidden="true"
                      />
                      <p className="min-w-0 break-words leading-snug">
                        <span className={`font-semibold ${style.labelColor}`}>
                          {style.label}
                        </span>
                        <span
                          className="mx-1.5 text-white/25"
                          aria-hidden="true"
                        >
                          /
                        </span>
                        <span className="text-zinc-200">
                          {formatNudgeMessage(nudge.message)}
                        </span>
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => handleDismissNudge(nudge)}
                      className="shrink-0 rounded-full p-1 text-zinc-400 transition-colors duration-150 hover:bg-white/10 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
                      aria-label={`Dismiss ${style.label} alert`}
                    >
                      <X className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  </div>
                </motion.div>
              );
            })}
          </AnimatePresence>
        </section>
      )}

      {/* Analytics Error Banner */}
      {analyticsError && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#FF5C5C]/30 bg-[#FF5C5C]/[0.08] px-4 py-3 text-xs text-zinc-100"
        >
          <div className="flex items-center gap-2.5">
            <AlertCircle
              className="h-4 w-4 shrink-0 text-[#FF5C5C]"
              aria-hidden="true"
            />
            <span>{analyticsError}</span>
          </div>
          <button
            type="button"
            onClick={() => setManualRefreshTick((n) => n + 1)}
            className="rounded-full border border-white/15 bg-[#18181B] px-3 py-1 text-xs font-medium text-white transition-colors duration-150 hover:bg-white/10 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
          >
            Retry
          </button>
        </div>
      )}

      {/* 1. Hero Block — "The Monthly Vibe" with Subtle Ambient Radial Glow */}
      <motion.section
        variants={SECTION_ITEM_VARIANTS}
        aria-label="Monthly overview"
        className="relative overflow-hidden rounded-3xl border border-white/[0.08] bg-[#121215] p-6 sm:p-8 lg:p-10"
      >
        {/* Restrained ambient radial glow reflecting budget health */}
        <div
          aria-hidden="true"
          className={`pointer-events-none absolute -right-24 -top-24 h-72 w-72 rounded-full blur-3xl transition-colors duration-500 ${
            budgetProgress?.isOver
              ? "bg-[#FF5C5C]/[0.09]"
              : "bg-[#CCFF00]/[0.06]"
          }`}
        />
        <div className="relative">
        {/* Top Row: Editorial Serif Heading + Verified Through Mono Tag */}
        <div className="flex flex-wrap items-baseline justify-between gap-3">
          <h1 className="font-editorial text-4xl italic leading-none tracking-[-0.01em] text-white sm:text-5xl">
            {monthName}, unpacked.
          </h1>
          <div
            className="inline-flex items-center gap-2 rounded-full border border-white/[0.08] bg-[#18181B] px-3 py-1"
            title={
              analytics?.verified_through
                ? `Latest statement date: ${formatIstDate(analytics.verified_through)}`
                : "Import a bank or UPI statement to verify entries"
            }
          >
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                verifiedShortDate ? "bg-emerald-400" : "bg-zinc-500"
              }`}
              aria-hidden="true"
            />
            <span className="font-meta text-zinc-400">
              {verifiedShortDate
                ? `Verified through ${verifiedShortDate}`
                : "No statement verified"}
            </span>
          </div>
        </div>

        {/* Centerpiece: Massive Net Spend + Inline Sub-stats */}
        {analyticsLoading && !analytics ? (
          <div className="mt-8 space-y-4">
            <div className="skeleton-obsidian h-3 w-24 rounded" />
            <div className="skeleton-obsidian h-14 w-64 rounded-xl" />
            <div className="skeleton-obsidian h-4 w-56 rounded" />
          </div>
        ) : (
          <div className="mt-8 flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
            <div>
              <p className="font-meta text-zinc-400">Net Spend</p>
              <p className="tabular-nums mt-2 text-5xl font-semibold leading-none tracking-tight text-white sm:text-6xl">
                {analytics ? (
                  <AnimatedInrValue value={analytics.net_spend} />
                ) : (
                  "₹0.00"
                )}
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-sm text-zinc-400 sm:pb-1">
              <span>
                Gross{" "}
                <span className="tabular-nums font-medium tracking-tight text-zinc-100">
                  {analytics ? formatInr(analytics.gross_spend) : "₹0.00"}
                </span>
              </span>
              <span className="text-white/20" aria-hidden="true">
                •
              </span>
              <span>
                Reimbursed{" "}
                <span className="tabular-nums font-medium tracking-tight text-zinc-100">
                  {analytics ? formatInr(analytics.total_reimbursed) : "₹0.00"}
                </span>
              </span>
            </div>
          </div>
        )}

        {/* Bottom of Hero: Budget HP Bar */}
        <div className="mt-8 border-t border-white/[0.06] pt-6">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1">
              <span
                className={`tabular-nums text-base font-semibold tracking-tight ${
                  budgetProgress?.isOver ? "text-[#FF5C5C]" : "text-white"
                }`}
              >
                {budgetProgress
                  ? budgetProgress.isOver
                    ? `${formatInr(budgetProgress.absVarianceStr)} over limit`
                    : `${formatInr(budgetProgress.varianceStr)} left`
                  : summaryLoading
                    ? "Calculating budget…"
                    : effectiveBudget
                      ? `${formatInr(effectiveBudget.spendLimit)} limit`
                      : "No budget limit set"}
              </span>
              {budgetProgress?.limitStr && (
                <span className="tabular-nums text-xs text-zinc-400">
                  of {formatInr(budgetProgress.limitStr)} / {budgetPeriodShort}
                </span>
              )}
            </div>

            <span
              className={`font-meta tabular-nums ${
                budgetProgress?.isOver
                  ? "text-[#FF5C5C]"
                  : (budgetProgress?.percentUsed ?? 0) >= 80
                    ? "text-amber-300"
                    : "text-zinc-300"
              }`}
            >
              {budgetProgress?.percentUsed !== null &&
              budgetProgress?.percentUsed !== undefined
                ? `${budgetProgress.percentUsed.toFixed(1)}% used`
                : summaryLoading
                  ? "Syncing…"
                  : "0.0% used"}
            </span>
          </div>

          <div
            className="mt-3 h-2.5 w-full overflow-hidden rounded-full bg-white/[0.06]"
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
            <motion.div
              className={`h-full rounded-full ${
                budgetProgress?.isOver
                  ? "bg-[#FF5C5C] shadow-[0_0_16px_rgba(255,92,92,0.4)]"
                  : (budgetProgress?.percentUsed ?? 0) >= 80
                    ? "bg-amber-400 shadow-[0_0_16px_rgba(251,191,36,0.3)]"
                    : "bg-[#CCFF00] shadow-[0_0_16px_rgba(204,255,0,0.35)]"
              }`}
              initial={{ width: "0%" }}
              animate={{
                width: `${
                  budgetProgress?.percentUsed !== null &&
                  budgetProgress?.percentUsed !== undefined
                    ? budgetProgress.clampedBarWidth
                    : 0
                }%`,
              }}
              transition={{ duration: 0.65, ease: [0.22, 1, 0.36, 1] }}
            />
          </div>
        </div>
        </div>
      </motion.section>

      {/* Empty State CTA */}
      {isZeroExpenses && !analyticsLoading && (
        <div className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-white/[0.08] bg-[#121215] px-6 py-5">
          <div>
            <h2 className="text-sm font-semibold text-white">
              No expenses recorded for {periodLabel}
            </h2>
            <p className="mt-0.5 text-xs text-zinc-400">
              Speak a quick note or log an entry manually to start unpacking
              your month.
            </p>
          </div>
          <button
            type="button"
            onClick={onQuickLog}
            className="inline-flex items-center gap-1.5 rounded-full bg-[#CCFF00] px-4 py-2 text-xs font-semibold text-[#09090B] transition-colors duration-150 hover:bg-[#D9FF33] focus:outline-none focus-visible:ring-2 focus-visible:ring-white"
          >
            <Mic className="h-3.5 w-3.5 stroke-[2.25]" aria-hidden="true" />
            <span>Log First Expense</span>
          </button>
        </div>
      )}

      {/* 2. Middle Asymmetric Row (12-column grid: 7 cols Left, 5 cols Right) */}
      <motion.section
        variants={SECTION_ITEM_VARIANTS}
        className="grid grid-cols-1 gap-5 lg:grid-cols-12"
      >
        {/* Left (7 cols) — Where It Went (Category Breakdown) */}
        <div className="rounded-3xl border border-white/[0.08] bg-[#121215] p-6 sm:p-7 lg:col-span-7">
          <div className="flex items-baseline justify-between gap-3">
            <div>
              <h2 className="font-editorial text-2xl tracking-tight text-white">
                Where it went
              </h2>
              <p className="mt-0.5 text-xs text-zinc-400">
                Ranked gross spend across categories
              </p>
            </div>
            <span className="font-meta text-zinc-400">{periodLabel}</span>
          </div>

          {analyticsLoading && !analytics ? (
            <div className="mt-6 space-y-4">
              {[1, 2, 3, 4].map((row) => (
                <div key={row} className="space-y-2">
                  <div className="flex justify-between">
                    <div className="skeleton-obsidian h-3.5 w-32 rounded" />
                    <div className="skeleton-obsidian h-3.5 w-20 rounded" />
                  </div>
                  <div className="skeleton-obsidian h-1.5 w-full rounded-full" />
                </div>
              ))}
            </div>
          ) : categoryBreakdown.items.length === 0 ? (
            <div className="mt-6 border-t border-white/[0.06] py-8 text-xs text-zinc-400">
              No category data yet. Logged expenses appear here automatically.
            </div>
          ) : (
            <ul className="mt-6 space-y-4">
              {categoryBreakdown.items.map((item) => (
                <li key={item.category} className="space-y-2">
                  <div className="flex items-baseline justify-between gap-4">
                    <span className="min-w-0 break-words text-sm font-medium text-zinc-100">
                      {item.category}
                    </span>
                    <div className="flex shrink-0 items-baseline gap-3">
                      <span className="font-meta tabular-nums text-zinc-400">
                        {item.share.toFixed(1)}%
                      </span>
                      <span className="tabular-nums min-w-[5.75rem] text-right text-sm font-semibold tracking-tight text-white">
                        {formatInr(item.rawTotal)}
                      </span>
                    </div>
                  </div>
                  <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/[0.06]">
                    <motion.div
                      className={`h-full rounded-full ${item.barClass}`}
                      initial={{ width: "0%" }}
                      animate={{ width: `${item.relativeWidth}%` }}
                      transition={{ duration: 0.65, ease: [0.22, 1, 0.36, 1] }}
                    />
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>

        {/* Right (5 cols) — How You Paid (Payment Modes) */}
        <div className="flex flex-col rounded-3xl border border-white/[0.08] bg-[#121215] p-6 sm:p-7 lg:col-span-5">
          <div>
            <h2 className="font-editorial text-2xl tracking-tight text-white">
              How you paid
            </h2>
            <p className="mt-0.5 text-xs text-zinc-400">
              Split across UPI, cash, and other modes
            </p>
          </div>

          {analyticsLoading && !analytics ? (
            <div className="mt-6 space-y-5">
              <div className="skeleton-obsidian h-2 w-full rounded-full" />
              <div className="space-y-3">
                {[1, 2, 3].map((row) => (
                  <div
                    key={row}
                    className="skeleton-obsidian h-10 w-full rounded-xl"
                  />
                ))}
              </div>
            </div>
          ) : paymentSplit.total === 0 ? (
            <div className="mt-6 border-t border-white/[0.06] py-8 text-xs text-zinc-400">
              No payment data yet. UPI, cash, and other entries appear here.
            </div>
          ) : (
            <div className="mt-6 flex flex-1 flex-col justify-between">
              <div>
                {/* Thin Segmented Lime / White / Zinc Progress Bar */}
                <div className="flex h-2 w-full gap-0.5 overflow-hidden rounded-full bg-white/[0.06]">
                  {paymentSplit.upi > 0 && (
                    <motion.div
                      className="h-full rounded-full bg-[#CCFF00]"
                      initial={{ width: "0%" }}
                      animate={{
                        width: `${(paymentSplit.upi / paymentSplit.total) * 100}%`,
                      }}
                      transition={{ duration: 0.65, ease: [0.22, 1, 0.36, 1] }}
                      title={`UPI: ${formatInr(analytics?.upi_total)}`}
                    />
                  )}
                  {paymentSplit.cash > 0 && (
                    <motion.div
                      className="h-full rounded-full bg-white"
                      initial={{ width: "0%" }}
                      animate={{
                        width: `${(paymentSplit.cash / paymentSplit.total) * 100}%`,
                      }}
                      transition={{ duration: 0.65, ease: [0.22, 1, 0.36, 1] }}
                      title={`Cash: ${formatInr(analytics?.cash_total)}`}
                    />
                  )}
                  {paymentSplit.unknown > 0 && (
                    <motion.div
                      className="h-full rounded-full bg-zinc-500"
                      initial={{ width: "0%" }}
                      animate={{
                        width: `${(paymentSplit.unknown / paymentSplit.total) * 100}%`,
                      }}
                      transition={{ duration: 0.65, ease: [0.22, 1, 0.36, 1] }}
                      title={`Other: ${formatInr(analytics?.unknown_total)}`}
                    />
                  )}
                </div>

                {/* Stacked Minimal Breakdown */}
                <ul className="mt-6 divide-y divide-white/[0.06]">
                  {[
                    {
                      label: "UPI",
                      subtitle: "Bank & UPI transfers",
                      raw: analytics?.upi_total ?? "0.00",
                      num: paymentSplit.upi,
                      swatch: "bg-[#CCFF00]",
                    },
                    {
                      label: "Cash",
                      subtitle: "Cash wallet",
                      raw: analytics?.cash_total ?? "0.00",
                      num: paymentSplit.cash,
                      swatch: "bg-white",
                    },
                    {
                      label: "Other",
                      subtitle: "Cards & unlabelled",
                      raw: analytics?.unknown_total ?? "0.00",
                      num: paymentSplit.unknown,
                      swatch: "bg-zinc-500",
                    },
                  ].map((mode) => {
                    const pct =
                      paymentSplit.total > 0
                        ? (mode.num / paymentSplit.total) * 100
                        : 0;
                    return (
                      <li
                        key={mode.label}
                        className="flex items-center justify-between gap-3 py-3.5 first:pt-0 last:pb-0"
                      >
                        <div className="flex min-w-0 items-center gap-3">
                          <span
                            className={`h-2 w-2 shrink-0 rounded-full ${mode.swatch}`}
                            aria-hidden="true"
                          />
                          <div className="min-w-0">
                            <p className="text-sm font-medium leading-tight text-zinc-100">
                              {mode.label}
                            </p>
                            <p className="mt-0.5 text-xs text-zinc-400">
                              {mode.subtitle}
                            </p>
                          </div>
                        </div>
                        <div className="shrink-0 text-right">
                          <p className="tabular-nums text-sm font-semibold leading-tight tracking-tight text-white">
                            {formatInr(mode.raw)}
                          </p>
                          <p className="font-meta tabular-nums mt-1 text-zinc-400">
                            {pct.toFixed(1)}%
                          </p>
                        </div>
                      </li>
                    );
                  })}
                </ul>
              </div>
            </div>
          )}
        </div>
      </motion.section>

      {/* 3. Bottom Editorial Digest — AI Period Review */}
      <motion.section
        variants={SECTION_ITEM_VARIANTS}
        aria-label="AI Period Review"
        className="overflow-hidden rounded-3xl border border-white/[0.08] bg-[#121215]"
      >
        {/* Digest Header */}
        <div className="flex flex-wrap items-center justify-between gap-4 border-b border-white/[0.06] px-6 py-5 sm:px-7">
          <div>
            <h2 className="font-editorial text-2xl tracking-tight text-white">
              Period digest
            </h2>
            <p className="font-meta mt-1 text-zinc-400">
              Sarvam-105B • Grounded in your ledger
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            {chatSummary && !summaryLoading && (
              <div className="inline-flex items-center gap-2 rounded-full border border-white/[0.08] bg-[#18181B] px-3 py-1.5">
                <span className="font-meta text-zinc-400">Variance</span>
                <span
                  className={`tabular-nums text-xs font-semibold tracking-tight ${
                    decimalToNumber(chatSummary.budget_variance) < 0
                      ? "text-[#FF5C5C]"
                      : "text-zinc-100"
                  }`}
                >
                  {decimalToNumber(chatSummary.budget_variance) > 0 ? "+" : ""}
                  {formatInr(chatSummary.budget_variance)}
                </span>
              </div>
            )}

            {/* Week | Month Pill Toggle */}
            <div
              className="inline-flex rounded-full border border-white/[0.08] bg-[#18181B] p-0.5"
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
                    className={`rounded-full px-3.5 py-1 text-xs font-medium capitalize transition-colors duration-150 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00] ${
                      active
                        ? "bg-white text-[#09090B]"
                        : "text-zinc-400 hover:text-white"
                    }`}
                  >
                    {period}
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        {/* Digest Body */}
        <div className="px-6 sm:px-7">
          {summaryLoading ? (
            <div className="space-y-4 py-6" aria-live="polite">
              <div className="space-y-3">
                {[1, 2, 3].map((row) => (
                  <div
                    key={row}
                    className="grid grid-cols-1 gap-2 py-2 sm:grid-cols-12 sm:gap-6"
                  >
                    <div className="skeleton-obsidian h-4 w-24 rounded sm:col-span-3" />
                    <div className="skeleton-obsidian h-4 w-full rounded sm:col-span-9" />
                  </div>
                ))}
              </div>
            </div>
          ) : summaryError ? (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-3 py-5 text-xs text-[#FF5C5C]"
            >
              <div className="flex items-center gap-2">
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{summaryError}</span>
              </div>
              <button
                type="button"
                onClick={() => setManualRefreshTick((n) => n + 1)}
                className="rounded-full border border-white/15 bg-[#18181B] px-3 py-1 font-medium text-white transition-colors duration-150 hover:bg-white/10 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
              >
                Retry
              </button>
            </div>
          ) : chatSummary ? (
            <div>
              {parsedReviewSections ? (
                <dl className="divide-y divide-white/[0.06]">
                  {parsedReviewSections.map((section) => {
                    const meta =
                      section.key === "on_track"
                        ? {
                            icon: CheckCircle2,
                            iconColor: "text-emerald-400",
                            labelColor: "text-zinc-200",
                          }
                        : section.key === "watch_out"
                          ? {
                              icon: AlertTriangle,
                              iconColor: "text-[#FF5C5C]",
                              labelColor: "text-zinc-200",
                            }
                          : {
                              icon: ArrowUpRight,
                              iconColor: "text-white",
                              labelColor: "text-zinc-200",
                            };
                    const Icon = meta.icon;
                    return (
                      <div
                        key={section.key}
                        className="grid grid-cols-1 gap-2 py-5 sm:grid-cols-12 sm:items-baseline sm:gap-6"
                      >
                        <dt className="flex items-center gap-2.5 sm:col-span-3">
                          <Icon
                            className={`h-4 w-4 shrink-0 ${meta.iconColor}`}
                            aria-hidden="true"
                          />
                          <span
                            className={`text-xs font-semibold tracking-tight ${meta.labelColor}`}
                          >
                            {section.label}
                          </span>
                        </dt>
                        <dd className="max-w-[70ch] text-sm leading-relaxed text-zinc-300 sm:col-span-9">
                          {section.text}
                        </dd>
                      </div>
                    );
                  })}
                </dl>
              ) : (
                <p className="max-w-[75ch] whitespace-pre-line py-5 text-sm leading-relaxed text-zinc-300">
                  {chatSummary.review}
                </p>
              )}

              {/* Subtle Top Expenses & Pending Drafts Footer */}
              {(chatSummary.top_expenses.length > 0 ||
                chatSummary.pending_drafts > 0) && (
                <div className="flex flex-wrap items-center justify-between gap-3 border-t border-white/[0.06] py-4 text-xs text-zinc-400">
                  {chatSummary.top_expenses.length > 0 ? (
                    <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                      <span className="font-meta text-zinc-400">Top spend</span>
                      {chatSummary.top_expenses.slice(0, 3).map((item) => (
                        <span
                          key={item.id}
                          className="inline-flex items-baseline gap-1.5"
                        >
                          <span className="max-w-44 truncate font-medium text-zinc-200">
                            {item.description || "Untitled"}
                          </span>
                          <span className="tabular-nums text-zinc-400">
                            {formatInr(item.amount)}
                          </span>
                        </span>
                      ))}
                    </div>
                  ) : (
                    <span />
                  )}
                  {chatSummary.pending_drafts > 0 && (
                    <span className="font-meta tabular-nums text-amber-300">
                      {chatSummary.pending_drafts} pending{" "}
                      {chatSummary.pending_drafts === 1 ? "draft" : "drafts"}
                    </span>
                  )}
                </div>
              )}
            </div>
          ) : null}
        </div>
      </motion.section>
    </motion.div>
  );
}
