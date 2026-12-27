import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
} from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  AlertCircle,
  CheckCircle2,
  Loader2,
  Mic,
  Plus,
  Square,
  Upload,
  X,
} from "lucide-react";
import {
  ApiError,
  createExpense,
  createExpensesFromVoice,
  type ExpenseResponse,
  type PaymentMode,
  type TransactionType,
} from "../lib/api";
import {
  formatBytes,
  formatElapsedSeconds,
  formatInr,
  formatIstDateTime,
  normalizePositiveAmount,
} from "../lib/format";

const MAX_AUDIO_BYTES = 15 * 1024 * 1024; // 15 MB matching backend MAX_AUDIO_UPLOAD_BYTES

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

const PAYMENT_MODES: Array<{ value: PaymentMode; label: string }> = [
  { value: "upi", label: "UPI" },
  { value: "cash", label: "Cash" },
  { value: "unknown", label: "Other" },
];

const TRANSACTION_TYPES: Array<{ value: TransactionType; label: string }> = [
  { value: "expense", label: "Expense" },
  { value: "income", label: "Income" },
  { value: "reimbursement", label: "Reimbursement" },
  { value: "refund", label: "Refund" },
];

type ModalTab = "voice" | "manual";

interface QuickLogModalProps {
  open: boolean;
  initialTab?: ModalTab;
  onClose: () => void;
  onLogged: (items: ExpenseResponse[]) => void;
  onRecordingChange?: (recording: boolean) => void;
}

function pickSupportedAudioMime(): { mimeType: string; extension: string } {
  if (typeof MediaRecorder === "undefined") {
    return { mimeType: "", extension: "webm" };
  }
  const candidates = [
    { mimeType: "audio/webm;codecs=opus", extension: "webm" },
    { mimeType: "audio/webm", extension: "webm" },
    { mimeType: "audio/ogg;codecs=opus", extension: "ogg" },
    { mimeType: "audio/mp4", extension: "m4a" },
  ];
  for (const candidate of candidates) {
    if (MediaRecorder.isTypeSupported(candidate.mimeType)) {
      return candidate;
    }
  }
  return { mimeType: "", extension: "webm" };
}

export function QuickLogModal({
  open,
  initialTab = "voice",
  onClose,
  onLogged,
  onRecordingChange,
}: QuickLogModalProps) {
  const [activeTab, setActiveTab] = useState<ModalTab>(initialTab);

  // Voice recording state
  const [isRecording, setIsRecording] = useState(false);
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [voiceSubmitting, setVoiceSubmitting] = useState(false);
  const [voiceError, setVoiceError] = useState<string | null>(null);
  const [createdItems, setCreatedItems] = useState<ExpenseResponse[] | null>(
    null,
  );
  const [uploadedFileName, setUploadedFileName] = useState<string | null>(null);

  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);
  const timerRef = useRef<number | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const shouldSubmitOnStopRef = useRef(true);

  // Manual form state
  const [amount, setAmount] = useState("");
  const [description, setDescription] = useState("");
  const [category, setCategory] = useState("");
  const [paymentMode, setPaymentMode] = useState<PaymentMode>("upi");
  const [transactionType, setTransactionType] =
    useState<TransactionType>("expense");
  const [isSplit, setIsSplit] = useState(false);
  const [manualSubmitting, setManualSubmitting] = useState(false);
  const [manualError, setManualError] = useState<string | null>(null);

  const isBusy = voiceSubmitting || manualSubmitting;

  const stopTimer = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const releaseStream = useCallback(() => {
    if (mediaStreamRef.current) {
      for (const track of mediaStreamRef.current.getTracks()) {
        track.stop();
      }
      mediaStreamRef.current = null;
    }
  }, []);

  const cleanupRecorder = useCallback(() => {
    shouldSubmitOnStopRef.current = false;
    stopTimer();
    const recorder = mediaRecorderRef.current;
    if (recorder && recorder.state !== "inactive") {
      try {
        recorder.stop();
      } catch {
        // Ignore stop errors during teardown
      }
    }
    mediaRecorderRef.current = null;
    releaseStream();
    setIsRecording(false);
  }, [releaseStream, stopTimer]);

  const resetAll = useCallback(() => {
    cleanupRecorder();
    setElapsedSeconds(0);
    setVoiceSubmitting(false);
    setVoiceError(null);
    setCreatedItems(null);
    setUploadedFileName(null);
    setAmount("");
    setDescription("");
    setCategory("");
    setPaymentMode("upi");
    setTransactionType("expense");
    setIsSplit(false);
    setManualSubmitting(false);
    setManualError(null);
    if (fileInputRef.current) {
      fileInputRef.current.value = "";
    }
  }, [cleanupRecorder]);

  useEffect(() => {
    if (open) {
      setActiveTab(initialTab);
      resetAll();
    } else {
      cleanupRecorder();
    }
  }, [open, initialTab, resetAll, cleanupRecorder]);

  useEffect(() => {
    return () => {
      cleanupRecorder();
    };
  }, [cleanupRecorder]);

  useEffect(() => {
    onRecordingChange?.(isRecording);
  }, [isRecording, onRecordingChange]);

  useEffect(() => {
    if (!open) return;
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape" && !isBusy && !isRecording) {
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, isBusy, isRecording, onClose]);

  const submitVoiceBlob = useCallback(
    async (blob: Blob, filename: string) => {
      setVoiceError(null);
      setCreatedItems(null);

      if (blob.size === 0) {
        setVoiceError("Recorded audio is empty. Please try again.");
        return;
      }
      if (blob.size > MAX_AUDIO_BYTES) {
        setVoiceError(
          `Audio file is ${formatBytes(blob.size)}. Maximum allowed size is 15 MB.`,
        );
        return;
      }

      setVoiceSubmitting(true);
      try {
        const items = await createExpensesFromVoice(blob, filename);
        setCreatedItems(items);
        onLogged(items);
      } catch (err) {
        if (err instanceof ApiError) {
          setVoiceError(err.message);
        } else {
          setVoiceError(
            "Could not parse the voice note. Please try again or use manual entry.",
          );
        }
      } finally {
        setVoiceSubmitting(false);
      }
    },
    [onLogged],
  );

  async function handleStartRecording() {
    setVoiceError(null);
    setCreatedItems(null);
    setUploadedFileName(null);

    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices?.getUserMedia ||
      typeof MediaRecorder === "undefined"
    ) {
      setVoiceError(
        "Audio recording is not supported in this browser. Please upload an audio file instead.",
      );
      return;
    }

    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      if (err instanceof DOMException && err.name === "NotAllowedError") {
        setVoiceError(
          "Microphone permission was denied. Allow mic access in your browser settings or upload an audio file below.",
        );
      } else if (err instanceof DOMException && err.name === "NotFoundError") {
        setVoiceError(
          "No microphone was found on this device. You can upload an audio file below instead.",
        );
      } else {
        setVoiceError(
          "Unable to access your microphone. Please check permissions or upload an audio file.",
        );
      }
      return;
    }

    const { mimeType, extension } = pickSupportedAudioMime();
    let recorder: MediaRecorder;
    try {
      recorder = mimeType
        ? new MediaRecorder(stream, { mimeType })
        : new MediaRecorder(stream);
    } catch {
      stream.getTracks().forEach((track) => track.stop());
      setVoiceError(
        "Could not initialize audio recorder. Please upload an audio file instead.",
      );
      return;
    }

    mediaStreamRef.current = stream;
    mediaRecorderRef.current = recorder;
    audioChunksRef.current = [];
    shouldSubmitOnStopRef.current = true;
    setElapsedSeconds(0);

    recorder.ondataavailable = (event: BlobEvent) => {
      if (event.data && event.data.size > 0) {
        audioChunksRef.current.push(event.data);
      }
    };

    recorder.onstop = () => {
      stopTimer();
      releaseStream();
      setIsRecording(false);
      mediaRecorderRef.current = null;

      if (!shouldSubmitOnStopRef.current) {
        audioChunksRef.current = [];
        return;
      }

      const finalType = recorder.mimeType || mimeType || "audio/webm";
      const audioBlob = new Blob(audioChunksRef.current, { type: finalType });
      audioChunksRef.current = [];
      const filename = `voice-log-${Date.now()}.${extension}`;
      void submitVoiceBlob(audioBlob, filename);
    };

    recorder.start(250);
    setIsRecording(true);
    timerRef.current = window.setInterval(() => {
      setElapsedSeconds((prev) => prev + 1);
    }, 1000);
  }

  function handleStopRecording() {
    const recorder = mediaRecorderRef.current;
    if (recorder && recorder.state !== "inactive") {
      shouldSubmitOnStopRef.current = true;
      recorder.stop();
    }
  }

  function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;

    setVoiceError(null);
    setCreatedItems(null);

    if (file.size === 0) {
      setVoiceError("Selected audio file is empty.");
      return;
    }
    if (file.size > MAX_AUDIO_BYTES) {
      setVoiceError(
        `"${file.name}" is ${formatBytes(file.size)}. Maximum allowed size is 15 MB.`,
      );
      return;
    }

    setUploadedFileName(file.name);
    void submitVoiceBlob(file, file.name);
  }

  async function handleManualSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setManualError(null);

    const normalizedAmount = normalizePositiveAmount(amount);
    if (!normalizedAmount) {
      setManualError("Enter a valid positive INR amount (e.g., 250 or 250.50).");
      return;
    }

    setManualSubmitting(true);
    try {
      const created = await createExpense({
        amount: normalizedAmount,
        occurred_at: new Date().toISOString(),
        description: description.trim(),
        category: category.trim() || null,
        payment_mode: paymentMode,
        transaction_type: transactionType,
        status: "draft",
        source: "manual",
        is_split: isSplit,
      });
      setCreatedItems([created]);
      onLogged([created]);
      setAmount("");
      setDescription("");
      setCategory("");
      setIsSplit(false);
    } catch (err) {
      if (err instanceof ApiError) {
        setManualError(err.message);
      } else {
        setManualError("Failed to log expense. Please try again.");
      }
    } finally {
      setManualSubmitting(false);
    }
  }

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          key="quick-log-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.16 }}
          className="fixed inset-0 z-50 flex items-end justify-center bg-black/75 p-0 backdrop-blur-sm sm:items-center sm:p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="quick-log-modal-title"
          onClick={(e) => {
            if (e.target === e.currentTarget && !isBusy && !isRecording) {
              onClose();
            }
          }}
        >
          <motion.div
            initial={{ opacity: 0, scale: 0.96, y: 12 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.96, y: 10 }}
            transition={{ type: "spring", stiffness: 420, damping: 32 }}
            className="overscroll-contain-modal max-h-[92vh] w-full overflow-y-auto rounded-t-3xl border border-white/10 bg-[#121215] sm:max-w-lg sm:rounded-3xl"
          >
        {/* Header */}
        <div className="sticky top-0 z-10 flex items-center justify-between border-b border-white/[0.06] bg-[#121215]/95 px-6 py-4 backdrop-blur-md">
          <div>
            <h2
              id="quick-log-modal-title"
              className="font-editorial text-2xl tracking-tight text-white"
            >
              Quick log
            </h2>
            <p className="text-xs text-zinc-400">
              Saved as draft until verified by bank/UPI statement
            </p>
          </div>
          <button
            type="button"
            onClick={() => {
              cleanupRecorder();
              onClose();
            }}
            disabled={isBusy}
            className="rounded-full p-1.5 text-zinc-400 transition-colors duration-150 hover:bg-white/10 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
            aria-label="Close quick log modal"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        {/* Mode Tabs */}
        <div className="px-6 pt-4">
          <div className="grid grid-cols-2 gap-1.5 rounded-full border border-white/[0.08] bg-[#18181B] p-1">
            <button
              type="button"
              disabled={isRecording || isBusy}
              aria-pressed={activeTab === "voice"}
              onClick={() => {
                setActiveTab("voice");
                setCreatedItems(null);
              }}
              className={`inline-flex items-center justify-center gap-2 rounded-full px-3 py-2 text-xs font-medium transition-colors duration-150 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00] ${
                activeTab === "voice"
                  ? "bg-white text-[#09090B]"
                  : "text-zinc-400 hover:text-white"
              }`}
            >
              <Mic className="h-3.5 w-3.5" aria-hidden="true" />
              Voice Note
            </button>
            <button
              type="button"
              disabled={isRecording || isBusy}
              aria-pressed={activeTab === "manual"}
              onClick={() => {
                setActiveTab("manual");
                setCreatedItems(null);
              }}
              className={`inline-flex items-center justify-center gap-2 rounded-full px-3 py-2 text-xs font-medium transition-colors duration-150 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00] ${
                activeTab === "manual"
                  ? "bg-white text-[#09090B]"
                  : "text-zinc-400 hover:text-white"
              }`}
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              Manual Entry
            </button>
          </div>
        </div>

        {/* Content */}
        <div className="px-6 py-5">
          {createdItems && createdItems.length > 0 && (
            <div className="mb-5 rounded-2xl border border-emerald-400/25 bg-emerald-400/[0.07] p-4">
              <div className="flex items-center gap-2 text-sm font-semibold text-emerald-300">
                <CheckCircle2 className="h-4 w-4 text-emerald-400" aria-hidden="true" />
                {createdItems.length === 1
                  ? "1 draft logged"
                  : `${createdItems.length} drafts logged`}
              </div>
              <ul className="mt-3 divide-y divide-white/[0.08]">
                {createdItems.map((item) => (
                  <li
                    key={item.id}
                    className="flex items-start justify-between gap-3 py-2.5 first:pt-0 last:pb-0"
                  >
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium text-white">
                        {item.description || "Untitled entry"}
                      </p>
                      <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[11px] text-zinc-300">
                        <span className="rounded-full border border-white/10 bg-[#18181B] px-2 py-0.5 font-medium text-zinc-200">
                          {item.category || "Uncategorized"}
                        </span>
                        <span className="rounded-full border border-white/10 bg-[#18181B] px-2 py-0.5 font-medium uppercase text-zinc-300">
                          {item.payment_mode}
                        </span>
                        <span className="rounded-full border border-white/10 bg-[#18181B] px-2 py-0.5 capitalize text-zinc-300">
                          {item.transaction_type}
                        </span>
                        {item.is_split && (
                          <span className="rounded-full border border-amber-400/30 bg-amber-400/10 px-2 py-0.5 font-medium text-amber-300">
                            Split
                          </span>
                        )}
                      </div>
                      <p className="font-meta mt-1.5 text-zinc-400">
                        {formatIstDateTime(item.occurred_at)} IST
                      </p>
                    </div>
                    <div className="shrink-0 text-right">
                      <p className="tabular-nums text-sm font-semibold tracking-tight text-white">
                        {formatInr(item.amount)}
                      </p>
                      <span className="mt-1 inline-block rounded-full border border-amber-400/30 bg-amber-400/10 px-2 py-0.5 text-[10px] font-medium capitalize text-amber-300">
                        {item.status}
                      </span>
                    </div>
                  </li>
                ))}
              </ul>
              <div className="mt-3 flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setCreatedItems(null)}
                  className="rounded-full border border-white/15 bg-[#18181B] px-3.5 py-1.5 text-xs font-medium text-zinc-200 transition-colors hover:bg-white/10 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
                >
                  Log another
                </button>
                <button
                  type="button"
                  onClick={onClose}
                  className="rounded-full bg-[#CCFF00] px-4 py-1.5 text-xs font-semibold text-[#09090B] transition-colors hover:bg-[#D9FF33] focus:outline-none focus-visible:ring-2 focus-visible:ring-white"
                >
                  Done
                </button>
              </div>
            </div>
          )}

          {activeTab === "voice" ? (
            <div className="space-y-4">
              <div className="flex flex-col items-center rounded-2xl border border-dashed border-white/15 bg-[#18181B]/70 px-6 py-8 text-center">
                {voiceSubmitting ? (
                  <>
                    <div className="flex h-16 w-16 items-center justify-center rounded-full border border-[#CCFF00]/30 bg-[#CCFF00]/10 text-[#CCFF00]">
                      <Loader2 className="h-7 w-7 animate-spin" aria-hidden="true" />
                    </div>
                    <p className="mt-4 text-sm font-medium text-white">
                      Transcribing with Saaras &amp; parsing…
                    </p>
                    <p className="mt-1 text-xs text-zinc-400">
                      {uploadedFileName
                        ? `Processing ${uploadedFileName}`
                        : "Extracting amounts, categories, and split hints"}
                    </p>
                  </>
                ) : isRecording ? (
                  <>
                    <button
                      type="button"
                      onClick={handleStopRecording}
                      className="flex h-16 w-16 items-center justify-center rounded-full bg-[#FF5C5C] text-[#09090B] ring-4 ring-[#FF5C5C]/25 transition-transform hover:bg-[#ff7373] focus:outline-none focus-visible:ring-2 focus-visible:ring-white active:scale-95"
                      aria-label="Stop recording"
                    >
                      <Square className="h-6 w-6 fill-current" aria-hidden="true" />
                    </button>
                    <p className="tabular-nums mt-4 text-lg font-semibold text-[#FF5C5C]">
                      {formatElapsedSeconds(elapsedSeconds)}
                    </p>
                    <p className="mt-1 text-xs text-zinc-400">
                      Recording… tap stop to transcribe and log
                    </p>
                  </>
                ) : (
                  <>
                    <button
                      type="button"
                      onClick={() => void handleStartRecording()}
                      className="flex h-16 w-16 items-center justify-center rounded-full bg-[#CCFF00] text-[#09090B] shadow-[0_0_24px_rgba(204,255,0,0.28)] transition-[background-color,transform] duration-150 hover:bg-[#D9FF33] focus:outline-none focus-visible:ring-2 focus-visible:ring-white active:scale-95"
                      aria-label="Start recording"
                    >
                      <Mic className="h-7 w-7 stroke-[2.25]" aria-hidden="true" />
                    </button>
                    <p className="mt-4 text-sm font-medium text-white">
                      Tap to speak your expense
                    </p>
                    <p className="mt-1 max-w-xs text-xs leading-relaxed text-zinc-400">
                      Supports English &amp; regional languages. Mention
                      multiple items in one note, cash vs. UPI, or split bills.
                    </p>
                  </>
                )}
              </div>

              <div className="relative flex items-center py-1">
                <div className="grow border-t border-white/[0.08]" />
                <span className="font-meta mx-3 shrink-0 text-zinc-400">or</span>
                <div className="grow border-t border-white/[0.08]" />
              </div>

              <div>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept="audio/*,.wav,.mp3,.m4a,.ogg,.webm,.flac,.aac"
                  onChange={handleFileChange}
                  disabled={isRecording || voiceSubmitting}
                  className="peer sr-only"
                  id="voice-file-upload"
                />
                <label
                  htmlFor="voice-file-upload"
                  className={`flex w-full items-center justify-center gap-2 rounded-full border border-white/10 bg-[#18181B] px-4 py-2.5 text-xs font-medium text-zinc-200 transition-colors hover:border-white/20 hover:bg-white/[0.06] hover:text-white peer-focus-visible:ring-2 peer-focus-visible:ring-[#CCFF00] ${
                    isRecording || voiceSubmitting
                      ? "pointer-events-none opacity-50"
                      : "cursor-pointer"
                  }`}
                >
                  <Upload className="h-3.5 w-3.5 text-zinc-400" aria-hidden="true" />
                  Upload audio file
                  <span className="font-normal text-zinc-400">(max 15 MB)</span>
                </label>
              </div>

              {voiceError && (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded-xl border border-[#FF5C5C]/30 bg-[#FF5C5C]/[0.08] px-3.5 py-2.5 text-xs text-[#FF5C5C]"
                >
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{voiceError}</span>
                </div>
              )}
            </div>
          ) : (
            <form onSubmit={handleManualSubmit} className="space-y-4">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label
                    htmlFor="manual-amount"
                    className="font-meta block text-zinc-400"
                  >
                    Amount (INR) <span className="text-[#FF5C5C]">*</span>
                  </label>
                  <div className="relative mt-1.5">
                    <span className="pointer-events-none absolute inset-y-0 left-0 flex items-center pl-3.5 text-sm font-medium text-zinc-400">
                      ₹
                    </span>
                    <input
                      id="manual-amount"
                      name="amount"
                      type="text"
                      inputMode="decimal"
                      autoComplete="off"
                      spellCheck={false}
                      required
                      value={amount}
                      onChange={(e) => setAmount(e.target.value)}
                      placeholder="250.00"
                      className="tabular-nums w-full rounded-xl border border-white/10 bg-[#18181B] py-2.5 pl-8 pr-3 text-sm text-white placeholder:text-zinc-500 focus:border-[#CCFF00]/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]/30"
                    />
                  </div>
                </div>

                <div>
                  <label
                    htmlFor="manual-category"
                    className="font-meta block text-zinc-400"
                  >
                    Category
                  </label>
                  <input
                    id="manual-category"
                    name="category"
                    type="text"
                    autoComplete="off"
                    list="expense-category-options"
                    maxLength={100}
                    value={category}
                    onChange={(e) => setCategory(e.target.value)}
                    placeholder="Food & Dining"
                    className="mt-1.5 w-full rounded-xl border border-white/10 bg-[#18181B] px-3 py-2.5 text-sm text-white placeholder:text-zinc-500 focus:border-[#CCFF00]/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]/30"
                  />
                  <datalist id="expense-category-options">
                    {CATEGORY_SUGGESTIONS.map((item) => (
                      <option key={item} value={item} />
                    ))}
                  </datalist>
                </div>
              </div>

              <div>
                <label
                  htmlFor="manual-description"
                  className="font-meta block text-zinc-400"
                >
                  Description
                </label>
                <input
                  id="manual-description"
                  name="description"
                  type="text"
                  autoComplete="off"
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="Lunch with team at MTR"
                  className="mt-1.5 w-full rounded-xl border border-white/10 bg-[#18181B] px-3 py-2.5 text-sm text-white placeholder:text-zinc-500 focus:border-[#CCFF00]/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]/30"
                />
              </div>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label
                    htmlFor="manual-payment-mode"
                    className="font-meta block text-zinc-400"
                  >
                    Payment Mode
                  </label>
                  <select
                    id="manual-payment-mode"
                    name="payment_mode"
                    value={paymentMode}
                    onChange={(e) =>
                      setPaymentMode(e.target.value as PaymentMode)
                    }
                    className="mt-1.5 w-full rounded-xl border border-white/10 bg-[#18181B] px-3 py-2.5 text-sm text-white focus:border-[#CCFF00]/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]/30"
                  >
                    {PAYMENT_MODES.map((mode) => (
                      <option key={mode.value} value={mode.value}>
                        {mode.label}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label
                    htmlFor="manual-transaction-type"
                    className="font-meta block text-zinc-400"
                  >
                    Transaction Type
                  </label>
                  <select
                    id="manual-transaction-type"
                    name="transaction_type"
                    value={transactionType}
                    onChange={(e) =>
                      setTransactionType(e.target.value as TransactionType)
                    }
                    className="mt-1.5 w-full rounded-xl border border-white/10 bg-[#18181B] px-3 py-2.5 text-sm text-white focus:border-[#CCFF00]/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]/30"
                  >
                    {TRANSACTION_TYPES.map((tx) => (
                      <option key={tx.value} value={tx.value}>
                        {tx.label}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <label className="flex cursor-pointer items-center justify-between rounded-2xl border border-white/[0.08] bg-[#18181B] px-4 py-3">
                <div>
                  <p className="text-sm font-medium text-white">Split Bill?</p>
                  <p className="text-xs text-zinc-400">
                    Mark fronted group bills so reimbursements can be netted
                  </p>
                </div>
                <input
                  type="checkbox"
                  checked={isSplit}
                  onChange={(e) => setIsSplit(e.target.checked)}
                  className="h-4 w-4 rounded border-white/20 bg-[#121215] accent-[#CCFF00] focus:ring-[#CCFF00]"
                />
              </label>

              {manualError && (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded-xl border border-[#FF5C5C]/30 bg-[#FF5C5C]/[0.08] px-3.5 py-2.5 text-xs text-[#FF5C5C]"
                >
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{manualError}</span>
                </div>
              )}

              <div className="flex items-center justify-end gap-2.5 pt-1">
                <button
                  type="button"
                  onClick={onClose}
                  disabled={manualSubmitting}
                  className="rounded-full border border-white/10 bg-[#18181B] px-4 py-2 text-xs font-medium text-zinc-300 transition-colors hover:bg-white/10 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={manualSubmitting}
                  className="inline-flex items-center gap-2 rounded-full bg-[#CCFF00] px-5 py-2 text-xs font-semibold text-[#09090B] transition-colors hover:bg-[#D9FF33] focus:outline-none focus-visible:ring-2 focus-visible:ring-white disabled:opacity-60"
                >
                  {manualSubmitting && (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  )}
                  Save Draft
                </button>
              </div>
            </form>
          )}
        </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
