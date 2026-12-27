import type { LucideIcon } from "lucide-react";
import { Mic } from "lucide-react";

interface PlaceholderPageProps {
  title: string;
  phaseLabel: string;
  description: string;
  icon: LucideIcon;
  highlights: string[];
  onQuickLog: () => void;
}

export function PlaceholderPage({
  title,
  phaseLabel,
  description,
  icon: Icon,
  highlights,
  onQuickLog,
}: PlaceholderPageProps) {
  return (
    <div className="mx-auto max-w-2xl rounded-3xl border border-white/[0.08] bg-[#121215] p-6 sm:p-8">
      <header className="border-b border-white/[0.06] pb-6">
        <div className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-full border border-white/[0.08] bg-[#18181B] text-zinc-300">
              <Icon className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
            </div>
            <h1 className="font-editorial text-3xl tracking-tight text-white">
              {title}
            </h1>
          </div>
          <span className="font-meta rounded-full border border-white/[0.08] bg-[#18181B] px-2.5 py-1 text-zinc-400">
            {phaseLabel}
          </span>
        </div>
        <p className="mt-3 text-sm leading-relaxed text-zinc-400">
          {description}
        </p>
      </header>

      <ul className="divide-y divide-white/[0.06] border-b border-white/[0.06]">
        {highlights.map((item) => (
          <li
            key={item}
            className="flex items-start gap-3 py-4 text-sm text-zinc-200"
          >
            <span
              className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-zinc-500"
              aria-hidden="true"
            />
            <span>{item}</span>
          </li>
        ))}
      </ul>

      <div className="flex flex-wrap items-center justify-between gap-4 pt-6">
        <p className="text-xs text-zinc-400">
          Voice and manual logging are live right now.
        </p>
        <button
          type="button"
          onClick={onQuickLog}
          className="inline-flex items-center gap-1.5 rounded-full bg-[#CCFF00] px-4 py-2 text-xs font-semibold text-[#09090B] transition-colors duration-150 hover:bg-[#D9FF33] focus:outline-none focus-visible:ring-2 focus-visible:ring-white"
        >
          <Mic className="h-3.5 w-3.5 stroke-[2.25]" aria-hidden="true" />
          <span>Quick Log</span>
        </button>
      </div>
    </div>
  );
}
