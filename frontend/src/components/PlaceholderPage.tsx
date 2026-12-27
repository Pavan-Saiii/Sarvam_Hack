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
    <div className="max-w-2xl">
      <header className="border-b border-zinc-200 pb-5">
        <div className="flex items-center gap-2.5">
          <Icon className="h-5 w-5 text-zinc-500" strokeWidth={1.75} aria-hidden="true" />
          <h1 className="text-2xl font-semibold tracking-[-0.025em] text-[#09090B]">
            {title}
          </h1>
        </div>
        <p className="mt-1.5 text-sm leading-relaxed text-zinc-600">
          {description}
        </p>
        <p className="mt-2 text-xs font-medium text-zinc-500">{phaseLabel}</p>
      </header>

      <ul className="divide-y divide-zinc-200 border-b border-zinc-200">
        {highlights.map((item) => (
          <li
            key={item}
            className="flex items-start gap-3 py-3.5 text-sm text-[#09090B]"
          >
            <span
              className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-[#065F46]"
              aria-hidden="true"
            />
            <span>{item}</span>
          </li>
        ))}
      </ul>

      <div className="flex flex-wrap items-center justify-between gap-4 py-5">
        <p className="text-xs text-zinc-600">
          Quick Log is active right now from any screen.
        </p>
        <button
          type="button"
          onClick={onQuickLog}
          className="inline-flex items-center gap-1.5 rounded-md bg-[#065F46] px-3.5 py-2 text-xs font-medium text-white transition-colors duration-150 hover:bg-[#064E3B] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#065F46] focus-visible:ring-offset-2"
        >
          <Mic className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Quick Log</span>
        </button>
      </div>
    </div>
  );
}
