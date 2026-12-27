import { AnimatePresence, motion } from "motion/react";
import { AlertCircle, CheckCircle2, Info, X } from "lucide-react";

export type ToastVariant = "success" | "error" | "info";

export interface ToastItem {
  id: string;
  message: string;
  variant: ToastVariant;
}

interface ToastStackProps {
  toasts: ToastItem[];
  onDismiss: (id: string) => void;
}

export function ToastStack({ toasts, onDismiss }: ToastStackProps) {
  return (
    <div
      aria-live="polite"
      aria-label="Notifications"
      className="pointer-events-none fixed right-5 top-5 z-[60] flex w-[calc(100vw-2.5rem)] max-w-sm flex-col gap-2.5"
    >
      <AnimatePresence initial={false} mode="popLayout">
        {toasts.map((toast) => {
          const isError = toast.variant === "error";
          const isSuccess = toast.variant === "success";
          const Icon = isError
            ? AlertCircle
            : isSuccess
              ? CheckCircle2
              : Info;

          return (
            <motion.div
              key={toast.id}
              layout
              role={isError ? "alert" : "status"}
              initial={{ opacity: 0, x: 20, scale: 0.96 }}
              animate={{ opacity: 1, x: 0, scale: 1 }}
              exit={{ opacity: 0, x: 24, scale: 0.94 }}
              transition={{
                type: "spring",
                stiffness: 420,
                damping: 32,
              }}
              className={`pointer-events-auto flex items-start justify-between gap-3 rounded-2xl border px-4 py-3 text-xs font-medium shadow-xl backdrop-blur-xl ${
                isError
                  ? "border-[#FF5C5C]/35 bg-[#121215]/95 text-zinc-100"
                  : isSuccess
                    ? "border-[#CCFF00]/25 bg-[#121215]/95 text-zinc-100"
                    : "border-white/[0.12] bg-[#121215]/95 text-zinc-200"
              }`}
            >
              <div className="flex min-w-0 items-start gap-2.5">
                <Icon
                  className={`mt-0.5 h-4 w-4 shrink-0 ${
                    isError
                      ? "text-[#FF5C5C]"
                      : isSuccess
                        ? "text-[#CCFF00]"
                        : "text-zinc-400"
                  }`}
                  aria-hidden="true"
                />
                <span className="min-w-0 break-words leading-relaxed">
                  {toast.message}
                </span>
              </div>
              <button
                type="button"
                onClick={() => onDismiss(toast.id)}
                className="shrink-0 rounded-full p-1 text-zinc-400 transition-colors hover:bg-white/10 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-[#CCFF00]"
                aria-label="Dismiss notification"
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </motion.div>
          );
        })}
      </AnimatePresence>
    </div>
  );
}
