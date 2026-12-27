import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
} from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  AlertCircle,
  ArrowUp,
  CheckCircle2,
  Mic,
  RotateCcw,
  Square,
} from "lucide-react";
import {
  ApiError,
  sendChatMessage,
  type ChatHistoryItem,
  type ChatResponse,
} from "../lib/api";
import { formatElapsedSeconds } from "../lib/format";

const SUGGESTED_PROMPTS = [
  "How much did I spend on food this month?",
  "Show my pending drafts",
  "Set my weekly budget to ₹5,000",
];

interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  transcript?: string | null;
  actionTaken?: string | null;
  isAudio?: boolean;
  isError?: boolean;
}

interface AssistantProps {
  onChatAction: (response: ChatResponse) => void;
  onErrorToast?: (message: string) => void;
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

export function Assistant({
  onChatAction,
  onErrorToast,
  onRecordingChange,
}: AssistantProps) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [history, setHistory] = useState<ChatHistoryItem[]>([]);
  const [inputValue, setInputValue] = useState("");
  const [sending, setSending] = useState(false);
  const [composerError, setComposerError] = useState<string | null>(null);

  // Voice push-to-talk state
  const [isRecording, setIsRecording] = useState(false);
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const timerRef = useRef<number | null>(null);
  const shouldSendOnStopRef = useRef(true);
  const scrollEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    onRecordingChange?.(isRecording);
  }, [isRecording, onRecordingChange]);

  useEffect(() => {
    scrollEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, sending]);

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

  useEffect(() => {
    return () => {
      shouldSendOnStopRef.current = false;
      stopTimer();
      const recorder = mediaRecorderRef.current;
      if (recorder && recorder.state !== "inactive") {
        try {
          recorder.stop();
        } catch {
          // Ignore teardown errors
        }
      }
      releaseStream();
    };
  }, [releaseStream, stopTimer]);

  const submitMessage = useCallback(
    async (opts: {
      text?: string;
      audio?: { blob: Blob; filename: string };
    }) => {
      const trimmed = opts.text?.trim() ?? "";
      if (!trimmed && !opts.audio) return;

      setComposerError(null);
      setSending(true);

      const userMsgId = `u-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
      const historySnapshot = [...history];

      setMessages((prev) => [
        ...prev,
        {
          id: userMsgId,
          role: "user",
          content: trimmed || "Voice message…",
          isAudio: Boolean(opts.audio),
        },
      ]);
      if (opts.text) setInputValue("");

      try {
        const res = await sendChatMessage({
          message: trimmed || undefined,
          audio: opts.audio,
          history: historySnapshot.length > 0 ? historySnapshot : undefined,
        });

        const resolvedUserText =
          (opts.audio ? res.transcript : null) || trimmed || "Voice message";

        setMessages((prev) => [
          ...prev.map((m) =>
            m.id === userMsgId
              ? {
                  ...m,
                  content: opts.audio ? resolvedUserText : m.content,
                  transcript: opts.audio ? res.transcript : null,
                }
              : m,
          ),
          {
            id: `a-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
            role: "assistant",
            content: res.reply,
            actionTaken: res.action_taken,
          },
        ]);

        setHistory((prev) => [
          ...prev,
          { role: "user", content: resolvedUserText },
          { role: "assistant", content: res.reply },
        ]);

        if (res.action_taken) {
          onChatAction(res);
        }
      } catch (err) {
        const message =
          err instanceof ApiError
            ? err.message
            : "Could not reach Lekha assistant. Please try again.";
        onErrorToast?.(message);
        setMessages((prev) => [
          ...prev,
          {
            id: `e-${Date.now()}`,
            role: "assistant",
            content: message,
            isError: true,
          },
        ]);
      } finally {
        setSending(false);
      }
    },
    [history, onChatAction, onErrorToast],
  );

  function handleFormSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (sending || isRecording || !inputValue.trim()) return;
    void submitMessage({ text: inputValue });
  }

  async function handleStartRecording() {
    setComposerError(null);
    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices?.getUserMedia ||
      typeof MediaRecorder === "undefined"
    ) {
      setComposerError("Voice recording is not supported in this browser.");
      return;
    }

    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      if (err instanceof DOMException && err.name === "NotAllowedError") {
        setComposerError(
          "Microphone permission denied. Allow mic access in browser settings.",
        );
      } else {
        setComposerError("Unable to access microphone on this device.");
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
      stream.getTracks().forEach((t) => t.stop());
      setComposerError("Could not initialize audio recorder.");
      return;
    }

    mediaStreamRef.current = stream;
    mediaRecorderRef.current = recorder;
    chunksRef.current = [];
    shouldSendOnStopRef.current = true;
    setElapsedSeconds(0);

    recorder.ondataavailable = (e: BlobEvent) => {
      if (e.data && e.data.size > 0) chunksRef.current.push(e.data);
    };

    recorder.onstop = () => {
      stopTimer();
      releaseStream();
      setIsRecording(false);
      mediaRecorderRef.current = null;

      if (!shouldSendOnStopRef.current) {
        chunksRef.current = [];
        return;
      }

      const blob = new Blob(chunksRef.current, {
        type: recorder.mimeType || mimeType || "audio/webm",
      });
      chunksRef.current = [];
      if (blob.size > 0) {
        void submitMessage({
          audio: { blob, filename: `chat-voice-${Date.now()}.${extension}` },
        });
      }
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
      shouldSendOnStopRef.current = true;
      recorder.stop();
    }
  }

  function handleResetConversation() {
    setMessages([]);
    setHistory([]);
    setComposerError(null);
  }

  return (
    <div className="mx-auto flex max-w-3xl flex-col pb-24">
      {/* Editorial Header */}
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-white/[0.06] pb-5">
        <div>
          <h1 className="font-editorial text-4xl italic leading-none tracking-[-0.01em] text-white sm:text-5xl">
            Ask Lekha.
          </h1>
          <p className="font-meta mt-2.5 text-zinc-400">
            Sarvam-105B • Grounded in your Postgres ledger
          </p>
        </div>

        {messages.length > 0 && (
          <button
            type="button"
            disabled={sending}
            onClick={handleResetConversation}
            className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.08] bg-[#121215] px-3 py-1.5 text-xs font-medium text-zinc-300 transition-colors hover:border-white/[0.16] hover:bg-[#18181B] hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00] disabled:opacity-50"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            <span>New chat</span>
          </button>
        )}
      </header>

      {/* Empty State with Suggested Prompt Chips */}
      {messages.length === 0 ? (
        <section className="py-12">
          <p className="font-meta text-center text-zinc-500">
            Suggested prompts
          </p>
          <div className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-3">
            {SUGGESTED_PROMPTS.map((prompt) => (
              <button
                key={prompt}
                type="button"
                disabled={sending || isRecording}
                onClick={() => void submitMessage({ text: prompt })}
                className="rounded-2xl border border-white/[0.08] bg-[#121215] p-4 text-left text-sm leading-snug text-zinc-200 transition-colors duration-150 hover:border-[#CCFF00]/40 hover:bg-[#18181B] hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00] disabled:opacity-50"
              >
                {prompt}
              </button>
            ))}
          </div>
        </section>
      ) : (
        /* Chat Thread */
        <section
          aria-label="Conversation"
          aria-live="polite"
          className="space-y-5 py-6"
        >
          <AnimatePresence initial={false}>
          {messages.map((msg) =>
            msg.role === "user" ? (
              <motion.div
                key={msg.id}
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
                className="flex justify-end"
              >
                <div className="max-w-[85%] rounded-2xl rounded-br-md border border-white/[0.1] bg-[#18181B] px-4 py-3 text-sm text-white sm:max-w-[75%]">
                  {msg.isAudio && msg.transcript && (
                    <p className="font-meta mb-1.5 flex items-center gap-1.5 text-zinc-400">
                      <Mic className="h-3 w-3 text-[#CCFF00]" aria-hidden="true" />
                      Transcript
                    </p>
                  )}
                  <p className="tabular-nums whitespace-pre-wrap leading-relaxed">
                    {msg.content}
                  </p>
                </div>
              </motion.div>
            ) : (
              <motion.div
                key={msg.id}
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
                className="flex flex-col items-start gap-2"
              >
                <div
                  className={`max-w-[90%] rounded-2xl rounded-bl-md border px-4 py-3.5 text-sm leading-relaxed sm:max-w-[80%] ${
                    msg.isError
                      ? "border-[#FF5C5C]/30 bg-[#FF5C5C]/[0.08] text-[#FF5C5C]"
                      : "border-white/[0.08] bg-[#121215] text-zinc-200"
                  }`}
                >
                  {msg.isError && (
                    <span className="mb-1 flex items-center gap-1.5 text-xs font-medium">
                      <AlertCircle className="h-3.5 w-3.5" aria-hidden="true" />
                      Request failed
                    </span>
                  )}
                  <p className="tabular-nums whitespace-pre-wrap">
                    {msg.content}
                  </p>
                </div>

                {/* Grounded Action Confirmation Chip */}
                {msg.actionTaken && (
                  <motion.div
                    initial={{ opacity: 0, scale: 0.88, y: 4 }}
                    animate={{ opacity: 1, scale: 1, y: 0 }}
                    transition={{
                      type: "spring",
                      stiffness: 420,
                      damping: 26,
                      delay: 0.08,
                    }}
                    className="inline-flex items-center gap-1.5 rounded-full border border-[#CCFF00]/30 bg-[#CCFF00]/[0.08] px-3 py-1 text-[11px] font-medium text-[#CCFF00]"
                  >
                    <CheckCircle2
                      className="h-3.5 w-3.5 shrink-0"
                      aria-hidden="true"
                    />
                    <span className="capitalize">{msg.actionTaken}</span>
                  </motion.div>
                )}
              </motion.div>
            ),
          )}
          </AnimatePresence>

          {/* Sleek 3-dot pulsing typing indicator */}
          {sending && (
            <motion.div
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.18 }}
              className="flex w-fit items-center gap-1.5 rounded-2xl rounded-bl-md border border-white/[0.08] bg-[#121215] px-4 py-3.5"
              aria-label="Assistant is typing"
            >
              {[0, 1, 2].map((dot) => (
                <motion.span
                  key={dot}
                  className="h-1.5 w-1.5 rounded-full bg-zinc-400"
                  animate={{ opacity: [0.3, 1, 0.3], y: [0, -3, 0] }}
                  transition={{
                    duration: 1.05,
                    repeat: Infinity,
                    delay: dot * 0.16,
                    ease: "easeInOut",
                  }}
                />
              ))}
            </motion.div>
          )}

          <div ref={scrollEndRef} />
        </section>
      )}

      {/* Fixed Composer Bar above Floating Bottom Dock */}
      <div className="fixed bottom-[calc(5.25rem+env(safe-area-inset-bottom))] left-1/2 z-30 w-[calc(100vw-1.5rem)] max-w-3xl -translate-x-1/2">
        {composerError && (
          <div
            role="alert"
            className="mb-2 flex items-center gap-2 rounded-full border border-[#FF5C5C]/30 bg-[#121215]/95 px-4 py-1.5 text-xs text-[#FF5C5C] backdrop-blur-md"
          >
            <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span className="truncate">{composerError}</span>
          </div>
        )}

        <form
          onSubmit={handleFormSubmit}
          className="flex items-center gap-2 rounded-full border border-white/[0.12] bg-zinc-900/90 p-1.5 pl-4 shadow-lg backdrop-blur-xl"
        >
          <label htmlFor="assistant-input" className="sr-only">
            Ask a question about your finances
          </label>
          <input
            id="assistant-input"
            name="message"
            type="text"
            autoComplete="off"
            disabled={sending || isRecording}
            value={inputValue}
            onChange={(e) => setInputValue(e.target.value)}
            placeholder={
              isRecording
                ? `Recording… ${formatElapsedSeconds(elapsedSeconds)}`
                : "Ask about spend, drafts, or budget…"
            }
            className="min-w-0 flex-1 bg-transparent text-sm text-white placeholder:text-zinc-500 focus:outline-none disabled:opacity-70"
          />

          {/* Push-to-Talk Mic Button */}
          <button
            type="button"
            disabled={sending}
            onClick={() =>
              isRecording ? handleStopRecording() : void handleStartRecording()
            }
            aria-label={isRecording ? "Stop and send voice query" : "Record voice query"}
            title={isRecording ? "Stop & send" : "Speak query"}
            className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-full transition-colors duration-150 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00] disabled:opacity-50 ${
              isRecording
                ? "bg-[#FF5C5C] text-[#09090B] ring-4 ring-[#FF5C5C]/20"
                : "border border-white/[0.1] bg-[#18181B] text-zinc-300 hover:bg-white/10 hover:text-white"
            }`}
          >
            {isRecording ? (
              <Square className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
            ) : (
              <Mic className="h-4 w-4" aria-hidden="true" />
            )}
          </button>

          {/* Send Button */}
          <button
            type="submit"
            disabled={sending || isRecording || !inputValue.trim()}
            aria-label="Send message"
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[#CCFF00] text-[#09090B] transition-[background-color,transform] duration-150 hover:bg-[#D9FF33] focus:outline-none focus-visible:ring-2 focus-visible:ring-white active:scale-95 disabled:opacity-35"
          >
            <ArrowUp className="h-4 w-4 stroke-[2.5]" aria-hidden="true" />
          </button>
        </form>
      </div>
    </div>
  );
}
