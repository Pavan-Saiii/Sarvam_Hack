import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
} from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  AlertCircle,
  AlertTriangle,
  Check,
  CheckCircle2,
  FileText,
  GitMerge,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Upload,
} from "lucide-react";
import {
  ApiError,
  getReviewQueue,
  importPdfStatement,
  resolveReviewItem,
  type PdfIngestionSummary,
  type ReviewItemResponse,
  type ReviewResolveAction,
} from "../lib/api";
import {
  decimalToNumber,
  formatBytes,
  formatInr,
  formatIstDateTime,
} from "../lib/format";

const MAX_PDF_BYTES = 20 * 1024 * 1024; // Matches backend MAX_PDF_UPLOAD_BYTES (20 MB)

const PIPELINE_STEPS = [
  { id: 0, label: "Uploading PDF" },
  { id: 1, label: "Document AI OCR" },
  { id: 2, label: "Reconciling with Postgres" },
] as const;

interface ImportReconcileProps {
  refreshKey: number;
  onDataChanged: (toastMessage?: string) => void;
  onErrorToast?: (message: string) => void;
}

export function ImportReconcile({
  refreshKey,
  onDataChanged,
  onErrorToast,
}: ImportReconcileProps) {
  // PDF upload & processing state
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [activeStep, setActiveStep] = useState(0);
  const [uploadingFile, setUploadingFile] = useState<{
    name: string;
    size: number;
  } | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [lastSummary, setLastSummary] = useState<{
    fileName: string;
    data: PdfIngestionSummary;
  } | null>(null);

  // Review queue state
  const [reviewItems, setReviewItems] = useState<ReviewItemResponse[]>([]);
  const [queueLoading, setQueueLoading] = useState(true);
  const [queueError, setQueueError] = useState<string | null>(null);
  const [selectedDraftByReviewId, setSelectedDraftByReviewId] = useState<
    Record<string, string>
  >({});
  const [resolvingByReviewId, setResolvingByReviewId] = useState<
    Record<string, ReviewResolveAction>
  >({});
  const [resolveErrors, setResolveErrors] = useState<Record<string, string>>(
    {},
  );
  const [queueRefreshTick, setQueueRefreshTick] = useState(0);

  // Step timer while POST /imports/pdf is in flight
  useEffect(() => {
    if (!uploading) {
      setActiveStep(0);
      return;
    }
    setActiveStep(0);
    const t1 = window.setTimeout(() => setActiveStep(1), 900);
    const t2 = window.setTimeout(() => setActiveStep(2), 3200);
    return () => {
      window.clearTimeout(t1);
      window.clearTimeout(t2);
    };
  }, [uploading]);

  const fetchQueue = useCallback(async (signal?: AbortSignal) => {
    setQueueLoading(true);
    setQueueError(null);
    try {
      const items = await getReviewQueue(signal);
      if (signal?.aborted) return;
      setReviewItems(items);
      // Pre-select the sole candidate draft for true 1-tap merges; leave ambiguous multi-match empty
      setSelectedDraftByReviewId((prev) => {
        const next: Record<string, string> = {};
        for (const item of items) {
          const id = item.expense.id;
          const prevSelection = prev[id];
          if (
            prevSelection &&
            item.candidates.some((c) => c.id === prevSelection)
          ) {
            next[id] = prevSelection;
          } else if (item.candidates.length === 1 && item.candidates[0]) {
            next[id] = item.candidates[0].id;
          }
        }
        return next;
      });
    } catch (err) {
      if (signal?.aborted) return;
      const msg =
        err instanceof ApiError
          ? err.message
          : "Unable to load review queue. Ensure the API server is running and retry.";
      setQueueError(msg);
      onErrorToast?.(msg);
    } finally {
      if (!signal?.aborted) {
        setQueueLoading(false);
      }
    }
  }, [onErrorToast]);

  useEffect(() => {
    const controller = new AbortController();
    void fetchQueue(controller.signal);
    return () => controller.abort();
  }, [fetchQueue, refreshKey, queueRefreshTick]);

  const handleUploadFile = useCallback(
    async (file: File) => {
      setUploadError(null);

      const isPdf =
        file.type === "application/pdf" ||
        file.name.toLowerCase().endsWith(".pdf");
      if (!isPdf) {
        setUploadError(
          `"${file.name}" is not a PDF statement. Please upload a .pdf file.`,
        );
        return;
      }
      if (file.size === 0) {
        setUploadError(`"${file.name}" is empty. Please select a valid PDF.`);
        return;
      }
      if (file.size > MAX_PDF_BYTES) {
        setUploadError(
          `"${file.name}" is ${formatBytes(file.size)}. Maximum allowed PDF size is 20 MB.`,
        );
        return;
      }

      setUploading(true);
      setUploadingFile({ name: file.name, size: file.size });
      try {
        const summary = await importPdfStatement(file);
        setLastSummary({ fileName: file.name, data: summary });
        onDataChanged(
          `Imported ${file.name}: ${summary.inserted} inserted, ${summary.merged} merged`,
        );
      } catch (err) {
        const msg =
          err instanceof ApiError
            ? err.message
            : "Failed to import PDF statement. Please try again.";
        setUploadError(msg);
        onErrorToast?.(msg);
      } finally {
        setUploading(false);
        setUploadingFile(null);
      }
    },
    [onDataChanged, onErrorToast],
  );

  function handleFileInputChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) {
      void handleUploadFile(file);
    }
  }

  function handleDragEnter(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    event.stopPropagation();
    if (!uploading) {
      setIsDragging(true);
    }
  }

  function handleDragOver(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    event.stopPropagation();
    if (!uploading && !isDragging) {
      setIsDragging(true);
    }
  }

  function handleDragLeave(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    event.stopPropagation();
    if (event.currentTarget.contains(event.relatedTarget as Node | null)) {
      return;
    }
    setIsDragging(false);
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    event.stopPropagation();
    setIsDragging(false);
    if (uploading) return;
    const file = event.dataTransfer.files?.[0];
    if (file) {
      void handleUploadFile(file);
    }
  }

  async function handleResolve(
    item: ReviewItemResponse,
    action: ReviewResolveAction,
  ) {
    const reviewId = item.expense.id;
    const selectedDraftId = selectedDraftByReviewId[reviewId] ?? null;

    if (action === "merge" && !selectedDraftId) {
      setResolveErrors((prev) => ({
        ...prev,
        [reviewId]: "Select a candidate draft before merging.",
      }));
      return;
    }

    setResolveErrors((prev) => {
      const next = { ...prev };
      delete next[reviewId];
      return next;
    });
    setResolvingByReviewId((prev) => ({ ...prev, [reviewId]: action }));

    try {
      await resolveReviewItem(reviewId, {
        action,
        target_draft_id: selectedDraftId,
      });

      setReviewItems((prev) => prev.filter((r) => r.expense.id !== reviewId));
      setSelectedDraftByReviewId((prev) => {
        const next = { ...prev };
        delete next[reviewId];
        return next;
      });
      onDataChanged(
        action === "merge"
          ? `Merged ${formatInr(item.expense.amount)} with draft`
          : `Verified ${formatInr(item.expense.amount)} as separate entry`,
      );
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : "Could not resolve review item. Please try again.";
      setResolveErrors((prev) => ({
        ...prev,
        [reviewId]: msg,
      }));
      onErrorToast?.(msg);
    } finally {
      setResolvingByReviewId((prev) => {
        const next = { ...prev };
        delete next[reviewId];
        return next;
      });
    }
  }

  return (
    <div className="space-y-6">
      {/* Editorial Header */}
      <header className="flex flex-wrap items-baseline justify-between gap-3">
        <div>
          <h1 className="font-editorial text-4xl italic leading-none tracking-[-0.01em] text-white sm:text-5xl">
            Import &amp; reconcile.
          </h1>
          <p className="font-meta mt-2.5 text-zinc-400">
            Document AI OCR • 3-Layer Hybrid Engine
          </p>
        </div>
      </header>

      {/* Top Section — PhonePe / Bank PDF Dropzone */}
      <section
        aria-label="Statement PDF import"
        className="rounded-3xl border border-white/[0.08] bg-[#121215] p-6 sm:p-8"
      >
        <input
          ref={fileInputRef}
          id="pdf-statement-upload"
          type="file"
          accept=".pdf,application/pdf"
          disabled={uploading}
          onChange={handleFileInputChange}
          className="sr-only"
        />

        {uploading ? (
          <div
            className="rounded-2xl border border-white/[0.08] bg-[#18181B] px-6 py-8 sm:px-8"
            aria-live="polite"
          >
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.06] pb-4">
              <div className="flex min-w-0 items-center gap-3">
                <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-white/[0.08] bg-[#121215] text-[#CCFF00]">
                  <Loader2
                    className="h-5 w-5 animate-spin"
                    aria-hidden="true"
                  />
                </div>
                <div className="min-w-0">
                  <p className="truncate text-sm font-semibold text-white">
                    {uploadingFile?.name ?? "Statement.pdf"}
                  </p>
                  <p className="font-meta mt-0.5 text-zinc-400">
                    {uploadingFile ? formatBytes(uploadingFile.size) : "PDF"} •
                    Processing statement…
                  </p>
                </div>
              </div>
            </div>

            {/* Subtle animated shimmer progress rail */}
            <div className="mt-5 h-1 w-full overflow-hidden rounded-full bg-white/[0.06]">
              <motion.div
                className="progress-shimmer h-full rounded-full"
                initial={{ width: "18%" }}
                animate={{
                  width:
                    activeStep === 0 ? "30%" : activeStep === 1 ? "68%" : "92%",
                }}
                transition={{ duration: 0.7, ease: [0.22, 1, 0.36, 1] }}
              />
            </div>

            <ol className="mt-5 grid grid-cols-1 gap-4 sm:grid-cols-3">
              {PIPELINE_STEPS.map((step) => {
                const isDone = activeStep > step.id;
                const isCurrent = activeStep === step.id;
                return (
                  <li
                    key={step.id}
                    className={`flex items-center gap-3 rounded-xl border px-4 py-3 transition-colors duration-200 ${
                      isCurrent
                        ? "border-[#CCFF00]/40 bg-[#CCFF00]/[0.06]"
                        : isDone
                          ? "border-emerald-400/25 bg-emerald-400/[0.05]"
                          : "border-white/[0.06] bg-[#121215]/70"
                    }`}
                  >
                    <span
                      className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold ${
                        isCurrent
                          ? "bg-[#CCFF00] text-[#09090B]"
                          : isDone
                            ? "bg-emerald-400/20 text-emerald-400"
                            : "bg-white/[0.06] text-zinc-500"
                      }`}
                    >
                      {isDone ? (
                        <Check className="h-3.5 w-3.5" aria-hidden="true" />
                      ) : isCurrent ? (
                        <Loader2
                          className="h-3.5 w-3.5 animate-spin"
                          aria-hidden="true"
                        />
                      ) : (
                        step.id + 1
                      )}
                    </span>
                    <span
                      className={`text-xs font-medium ${
                        isCurrent
                          ? "text-white"
                          : isDone
                            ? "text-emerald-300"
                            : "text-zinc-500"
                      }`}
                    >
                      {step.label}
                    </span>
                  </li>
                );
              })}
            </ol>
          </div>
        ) : (
          <div
            onDragEnter={handleDragEnter}
            onDragOver={handleDragOver}
            onDragLeave={handleDragLeave}
            onDrop={handleDrop}
            className={`group flex flex-col items-center justify-center rounded-2xl border border-dashed px-6 py-10 text-center transition-colors duration-150 ${
              isDragging
                ? "border-[#CCFF00] bg-[#CCFF00]/[0.05]"
                : "border-white/[0.14] bg-[#18181B]/60 hover:border-white/[0.25] hover:bg-[#18181B]"
            }`}
          >
            <div
              className={`flex h-12 w-12 items-center justify-center rounded-2xl border transition-colors duration-150 ${
                isDragging
                  ? "border-[#CCFF00]/40 bg-[#CCFF00]/15 text-[#CCFF00]"
                  : "border-white/[0.08] bg-[#121215] text-zinc-300 group-hover:text-white"
              }`}
            >
              <Upload className="h-5 w-5" aria-hidden="true" />
            </div>

            <p className="mt-4 text-sm font-medium text-white">
              Drop your PhonePe or bank PDF statement here
            </p>
            <p className="mt-1 text-xs text-zinc-400">
              Parsed locally via Document AI and matched against your drafts
            </p>

            <div className="mt-5 flex flex-wrap items-center justify-center gap-3">
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className="inline-flex items-center gap-2 rounded-full bg-[#CCFF00] px-5 py-2 text-xs font-semibold tracking-tight text-[#09090B] transition-[background-color,transform] duration-150 hover:bg-[#D9FF33] focus:outline-none focus-visible:ring-2 focus-visible:ring-white active:scale-[0.98]"
              >
                <FileText className="h-3.5 w-3.5 stroke-[2.25]" aria-hidden="true" />
                <span>Browse PDF</span>
              </button>
              <span className="font-meta text-zinc-500">
                .PDF • Max 20&nbsp;MB
              </span>
            </div>
          </div>
        )}

        {/* Inline Upload Error */}
        {uploadError && (
          <div
            role="alert"
            className="mt-4 flex items-start gap-2.5 rounded-2xl border border-[#FF5C5C]/30 bg-[#FF5C5C]/[0.08] px-4 py-3 text-xs text-zinc-100"
          >
            <AlertCircle
              className="mt-0.5 h-4 w-4 shrink-0 text-[#FF5C5C]"
              aria-hidden="true"
            />
            <span className="min-w-0 break-words leading-relaxed">
              {uploadError}
            </span>
          </div>
        )}

        {/* Import Result Summary Card */}
        {lastSummary && !uploading && (
          <div className="mt-6 rounded-2xl border border-white/[0.08] bg-[#18181B] p-5 sm:p-6">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.06] pb-4">
              <div className="min-w-0">
                <p className="font-meta text-zinc-400">Import summary</p>
                <p className="mt-1 truncate text-sm font-semibold text-white">
                  {lastSummary.fileName}
                  <span className="tabular-nums ml-2 text-xs font-normal text-zinc-400">
                    ({lastSummary.data.total_rows}{" "}
                    {lastSummary.data.total_rows === 1 ? "row" : "rows"} parsed)
                  </span>
                </p>
              </div>

              {/* Debit Checksum Badge */}
              {lastSummary.data.statement_total_debits === null ? (
                <div
                  className={`inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-medium ${
                    lastSummary.data.checksum_passed
                      ? "border-amber-400/25 bg-amber-400/[0.08] text-amber-200"
                      : "border-[#FF5C5C]/30 bg-[#FF5C5C]/[0.08] text-[#FF5C5C]"
                  }`}
                >
                  <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>
                    {lastSummary.data.checksum_passed
                      ? "Statement total unavailable"
                      : "Checksum unavailable (malformed rows)"}
                  </span>
                </div>
              ) : lastSummary.data.checksum_passed ? (
                <div className="inline-flex items-center gap-2 rounded-full border border-emerald-400/30 bg-emerald-400/[0.08] px-3 py-1.5 text-xs font-medium text-emerald-300">
                  <ShieldCheck className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>Debit checksum passed</span>
                </div>
              ) : (
                <div className="inline-flex items-center gap-2 rounded-full border border-[#FF5C5C]/35 bg-[#FF5C5C]/[0.1] px-3 py-1.5 text-xs font-medium text-[#FF5C5C]">
                  <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>
                    Checksum mismatch (diff{" "}
                    <span className="tabular-nums font-semibold">
                      {decimalToNumber(lastSummary.data.discrepancy) > 0
                        ? "+"
                        : ""}
                      {formatInr(lastSummary.data.discrepancy)}
                    </span>
                    )
                  </span>
                </div>
              )}
            </div>

            {/* Counter Breakdown */}
            <dl className="mt-5 grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-5">
              {[
                {
                  label: "Inserted",
                  value: lastSummary.data.inserted,
                  tone: "text-white",
                },
                {
                  label: "Merged with Drafts",
                  value: lastSummary.data.merged,
                  tone: "text-emerald-300",
                },
                {
                  label: "Skipped (Duplicate UTR)",
                  value: lastSummary.data.skipped,
                  tone: "text-zinc-300",
                },
                {
                  label: "Needs Review",
                  value: lastSummary.data.needs_review,
                  tone:
                    lastSummary.data.needs_review > 0
                      ? "text-amber-300"
                      : "text-zinc-300",
                },
                {
                  label: "Skipped Malformed Rows",
                  value: lastSummary.data.skipped_malformed_rows,
                  tone:
                    lastSummary.data.skipped_malformed_rows > 0
                      ? "text-[#FF5C5C]"
                      : "text-zinc-300",
                },
              ].map((stat) => (
                <div
                  key={stat.label}
                  className="rounded-xl border border-white/[0.06] bg-[#121215] px-3.5 py-3"
                >
                  <dt className="text-[11px] leading-snug text-zinc-400">
                    {stat.label}
                  </dt>
                  <dd
                    className={`tabular-nums mt-1.5 text-2xl font-semibold leading-none tracking-tight ${stat.tone}`}
                  >
                    {stat.value}
                  </dd>
                </div>
              ))}
            </dl>

            <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-white/[0.06] pt-3.5 text-xs text-zinc-400">
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                <span>
                  Parsed debits{" "}
                  <span className="tabular-nums font-medium text-zinc-200">
                    {formatInr(lastSummary.data.parsed_debit_total)}
                  </span>
                </span>
                {lastSummary.data.statement_total_debits !== null && (
                  <span>
                    Statement total{" "}
                    <span className="tabular-nums font-medium text-zinc-200">
                      {formatInr(lastSummary.data.statement_total_debits)}
                    </span>
                  </span>
                )}
              </div>
              {lastSummary.data.ignored > 0 && (
                <span className="font-meta text-zinc-500">
                  {lastSummary.data.ignored} noise / ignored filtered
                </span>
              )}
            </div>
          </div>
        )}
      </section>

      {/* Bottom Section — 1-Tap Review Queue */}
      <section aria-label="Review queue" className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3 px-1">
          <div className="flex items-center gap-3">
            <h2 className="font-editorial text-3xl tracking-tight text-white">
              Review queue
            </h2>
            <span
              className={`font-meta tabular-nums inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 ${
                reviewItems.length > 0
                  ? "border-amber-400/30 bg-amber-400/[0.08] text-amber-300"
                  : "border-white/[0.08] bg-[#121215] text-zinc-400"
              }`}
            >
              {reviewItems.length} pending
            </span>
          </div>

          <button
            type="button"
            onClick={() => setQueueRefreshTick((n) => n + 1)}
            disabled={queueLoading}
            className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.08] bg-[#121215] px-3 py-1.5 text-xs font-medium text-zinc-300 transition-colors duration-150 hover:border-white/[0.16] hover:bg-[#18181B] hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00] disabled:opacity-60"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${queueLoading ? "animate-spin" : ""}`}
              aria-hidden="true"
            />
            <span>Refresh queue</span>
          </button>
        </div>

        {/* Queue Fetch Error */}
        {queueError && (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#FF5C5C]/30 bg-[#FF5C5C]/[0.08] px-4 py-3 text-xs text-zinc-100"
          >
            <div className="flex items-center gap-2">
              <AlertCircle
                className="h-4 w-4 shrink-0 text-[#FF5C5C]"
                aria-hidden="true"
              />
              <span>{queueError}</span>
            </div>
            <button
              type="button"
              onClick={() => setQueueRefreshTick((n) => n + 1)}
              className="rounded-full border border-white/15 bg-[#18181B] px-3 py-1 font-medium text-white hover:bg-white/10 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
            >
              Retry
            </button>
          </div>
        )}

        {/* Loading Skeleton */}
        {queueLoading && reviewItems.length === 0 ? (
          <div className="space-y-4">
            {[1, 2].map((skeleton) => (
              <div
                key={skeleton}
                className="rounded-3xl border border-white/[0.08] bg-[#121215] p-6"
              >
                <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
                  <div className="space-y-3">
                    <div className="skeleton-obsidian h-3 w-28 rounded" />
                    <div className="skeleton-obsidian h-8 w-36 rounded-lg" />
                    <div className="skeleton-obsidian h-4 w-48 rounded" />
                  </div>
                  <div className="space-y-3">
                    <div className="skeleton-obsidian h-3 w-28 rounded" />
                    <div className="skeleton-obsidian h-16 w-full rounded-2xl" />
                  </div>
                </div>
              </div>
            ))}
          </div>
        ) : reviewItems.length === 0 && !queueError ? (
          /* Calm Obsidian Empty State */
          <div className="rounded-3xl border border-white/[0.08] bg-[#121215] px-6 py-12 text-center">
            <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-full border border-emerald-400/20 bg-emerald-400/[0.08] text-emerald-400">
              <CheckCircle2 className="h-5 w-5" aria-hidden="true" />
            </div>
            <p className="mt-4 text-sm font-medium text-zinc-100">
              All caught up — zero ambiguous transactions to review.
            </p>
            <p className="mt-1 text-xs text-zinc-400">
              Any low-confidence matches from future statement imports will
              appear here.
            </p>
          </div>
        ) : (
          /* Side-by-Side Comparison Cards with smooth exit & layout shift */
          <div className="space-y-4">
            <AnimatePresence initial={false} mode="popLayout">
            {reviewItems.map((item) => {
              const reviewId = item.expense.id;
              const selectedDraftId = selectedDraftByReviewId[reviewId] ?? null;
              const resolvingAction = resolvingByReviewId[reviewId] ?? null;
              const isResolving = resolvingAction !== null;
              const itemError = resolveErrors[reviewId];

              return (
                <motion.article
                  key={reviewId}
                  layout
                  initial={{ opacity: 0, y: 12 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, x: -24, scale: 0.98 }}
                  transition={{
                    type: "spring",
                    stiffness: 380,
                    damping: 32,
                  }}
                  className="overflow-hidden rounded-3xl border border-white/[0.08] bg-[#121215]"
                >
                  <div className="grid grid-cols-1 divide-y divide-white/[0.06] lg:grid-cols-2 lg:divide-x lg:divide-y-0">
                    {/* Left Column — Bank / PDF Row */}
                    <div className="p-6">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-meta text-zinc-400">
                          Bank / PDF Row
                        </span>
                        <span className="font-meta rounded-full border border-white/[0.08] bg-[#18181B] px-2.5 py-0.5 text-zinc-300">
                          {item.expense.payment_mode}
                        </span>
                      </div>

                      <p className="tabular-nums mt-4 text-3xl font-semibold leading-none tracking-tight text-white">
                        {formatInr(item.expense.amount)}
                      </p>

                      <p className="mt-3 break-words text-sm font-medium text-zinc-100">
                        {item.expense.description || "Untitled statement entry"}
                      </p>

                      <dl className="mt-4 space-y-2 border-t border-white/[0.06] pt-4 text-xs">
                        <div className="flex items-baseline justify-between gap-3">
                          <dt className="font-meta text-zinc-500">IST Date</dt>
                          <dd className="tabular-nums text-zinc-300">
                            {formatIstDateTime(item.expense.occurred_at)} IST
                          </dd>
                        </div>
                        <div className="flex items-baseline justify-between gap-3">
                          <dt className="font-meta text-zinc-500">Type</dt>
                          <dd className="capitalize text-zinc-300">
                            {item.expense.transaction_type}
                          </dd>
                        </div>
                        <div className="flex items-baseline justify-between gap-3">
                          <dt className="font-meta text-zinc-500">UTR Ref</dt>
                          <dd className="break-all font-mono text-[11px] text-zinc-200">
                            {item.expense.utr_id ?? "No UTR"}
                          </dd>
                        </div>
                      </dl>
                    </div>

                    {/* Right Column — Candidate Drafts */}
                    <div className="p-6">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-meta text-zinc-400">
                          Candidate Drafts
                        </span>
                        <span className="font-meta tabular-nums text-zinc-500">
                          {item.candidates.length}{" "}
                          {item.candidates.length === 1 ? "match" : "matches"}
                        </span>
                      </div>

                      {item.candidates.length === 0 ? (
                        <div className="mt-4 rounded-2xl border border-dashed border-white/[0.1] bg-[#18181B]/60 px-4 py-6 text-center text-xs text-zinc-400">
                          No matching manual or voice drafts found. Select{" "}
                          <span className="font-medium text-zinc-200">
                            Keep Both
                          </span>{" "}
                          to verify this bank entry.
                        </div>
                      ) : (
                        <div
                          className="mt-4 space-y-2.5"
                          role="radiogroup"
                          aria-label={`Candidate drafts for ${item.expense.description || formatInr(item.expense.amount)}`}
                        >
                          {item.candidates.map((candidate) => {
                            const selected = selectedDraftId === candidate.id;
                            return (
                              <button
                                key={candidate.id}
                                type="button"
                                role="radio"
                                aria-checked={selected}
                                disabled={isResolving}
                                onClick={() => {
                                  setSelectedDraftByReviewId((prev) => ({
                                    ...prev,
                                    [reviewId]: candidate.id,
                                  }));
                                  setResolveErrors((prev) => {
                                    const next = { ...prev };
                                    delete next[reviewId];
                                    return next;
                                  });
                                }}
                                className={`flex w-full items-start gap-3 rounded-2xl border p-3.5 text-left transition-colors duration-150 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00] ${
                                  selected
                                    ? "border-[#CCFF00]/50 bg-[#CCFF00]/[0.06]"
                                    : "border-white/[0.08] bg-[#18181B]/70 hover:border-white/[0.18] hover:bg-[#18181B]"
                                }`}
                              >
                                <span
                                  className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border ${
                                    selected
                                      ? "border-[#CCFF00] bg-[#CCFF00]"
                                      : "border-zinc-500 bg-transparent"
                                  }`}
                                  aria-hidden="true"
                                >
                                  {selected && (
                                    <span className="h-1.5 w-1.5 rounded-full bg-[#09090B]" />
                                  )}
                                </span>

                                <div className="min-w-0 flex-1">
                                  <div className="flex items-baseline justify-between gap-2">
                                    <p className="min-w-0 break-words text-sm font-medium text-white">
                                      {candidate.description ||
                                        "Untitled draft"}
                                    </p>
                                    <span className="tabular-nums shrink-0 text-sm font-semibold text-white">
                                      {formatInr(candidate.amount)}
                                    </span>
                                  </div>
                                  <div className="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs text-zinc-400">
                                    <span className="tabular-nums">
                                      {formatIstDateTime(candidate.occurred_at)}{" "}
                                      IST
                                    </span>
                                    <span
                                      className="text-white/20"
                                      aria-hidden="true"
                                    >
                                      •
                                    </span>
                                    <span>
                                      {candidate.category || "Uncategorized"}
                                    </span>
                                    <span
                                      className="text-white/20"
                                      aria-hidden="true"
                                    >
                                      •
                                    </span>
                                    <span className="uppercase">
                                      {candidate.payment_mode}
                                    </span>
                                  </div>
                                </div>
                              </button>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  </div>

                  {/* Action Footer */}
                  <div className="flex flex-col gap-3 border-t border-white/[0.06] bg-[#18181B]/40 px-6 py-4 sm:flex-row sm:items-center sm:justify-between">
                    <div className="min-w-0 flex-1">
                      {itemError ? (
                        <p
                          role="alert"
                          className="flex items-center gap-2 text-xs text-[#FF5C5C]"
                        >
                          <AlertCircle
                            className="h-3.5 w-3.5 shrink-0"
                            aria-hidden="true"
                          />
                          <span className="min-w-0 break-words">
                            {itemError}
                          </span>
                        </p>
                      ) : (
                        <p className="text-xs text-zinc-400">
                          {item.candidates.length > 1 && !selectedDraftId
                            ? "Select the matching draft above to merge."
                            : selectedDraftId
                              ? "Merging attaches the official UTR and keeps your draft description & category."
                              : "Keeping verifies this bank entry without altering drafts."}
                        </p>
                      )}
                    </div>

                    <div className="flex shrink-0 flex-wrap items-center gap-2.5">
                      <button
                        type="button"
                        disabled={isResolving}
                        onClick={() => void handleResolve(item, "keep_both")}
                        className="inline-flex items-center justify-center gap-2 rounded-full border border-white/[0.14] bg-transparent px-4 py-2 text-xs font-medium text-zinc-200 transition-colors duration-150 hover:border-white/[0.25] hover:bg-white/[0.06] hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00] disabled:opacity-50"
                      >
                        {resolvingAction === "keep_both" && (
                          <Loader2
                            className="h-3.5 w-3.5 animate-spin"
                            aria-hidden="true"
                          />
                        )}
                        <span>Keep Both</span>
                      </button>

                      <button
                        type="button"
                        disabled={isResolving || !selectedDraftId}
                        onClick={() => void handleResolve(item, "merge")}
                        className="inline-flex items-center justify-center gap-2 rounded-full bg-[#CCFF00] px-4 py-2 text-xs font-semibold tracking-tight text-[#09090B] transition-[background-color,transform] duration-150 hover:bg-[#D9FF33] focus:outline-none focus-visible:ring-2 focus-visible:ring-white active:scale-[0.98] disabled:opacity-40"
                      >
                        {resolvingAction === "merge" ? (
                          <Loader2
                            className="h-3.5 w-3.5 animate-spin"
                            aria-hidden="true"
                          />
                        ) : (
                          <GitMerge
                            className="h-3.5 w-3.5 stroke-[2.25]"
                            aria-hidden="true"
                          />
                        )}
                        <span>Merge with Draft</span>
                      </button>
                    </div>
                  </div>
                </motion.article>
              );
            })}
            </AnimatePresence>
          </div>
        )}
      </section>
    </div>
  );
}
