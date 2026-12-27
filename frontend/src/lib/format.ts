/**
 * Exact INR and IST formatting utilities.
 * Keeps currency formatting string/integer-based so Decimal strings never lose precision.
 */

const IST_DATE_FORMATTER = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  day: "numeric",
  month: "short",
  year: "numeric",
});

const IST_DATE_TIME_FORMATTER = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "numeric",
  minute: "2-digit",
  hour12: true,
});

const IST_MONTH_YEAR_FORMATTER = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  month: "long",
  year: "numeric",
});

function groupIndianDigits(intDigits: string): string {
  const cleaned = intDigits.replace(/^0+(?=\d)/, "");
  if (cleaned.length <= 3) return cleaned;
  const lastThree = cleaned.slice(-3);
  const rest = cleaned.slice(0, -3);
  const groupedRest = rest.replace(/\B(?=(\d{2})+(?!\d))/g, ",");
  return `${groupedRest},${lastThree}`;
}

export function formatInr(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") {
    return "₹0.00";
  }

  const raw = typeof value === "number" ? value.toFixed(2) : value.trim();
  const match = raw.match(/^([+-])?(\d+)(?:\.(\d+))?$/);
  if (!match) {
    return "₹0.00";
  }

  const sign = match[1] === "-" ? "-" : "";
  const integerPart = match[2] ?? "0";
  const decimalRaw = match[3] ?? "";
  const decimalPart = (decimalRaw + "00").slice(0, 2);

  // Avoid displaying "-₹0.00"
  const isZero = /^0+$/.test(integerPart) && decimalPart === "00";
  const finalSign = isZero ? "" : sign;

  return `${finalSign}₹${groupIndianDigits(integerPart)}.${decimalPart}`;
}

/**
 * Formats INR cleanly, dropping trailing ".00" for compact labels like "₹5,000".
 */
export function formatInrTrimmed(value: string | number | null | undefined): string {
  const formatted = formatInr(value);
  return formatted.endsWith(".00") ? formatted.slice(0, -3) : formatted;
}

export function formatInrCompact(value: string | number): string {
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(num)) return "₹0";
  const abs = Math.abs(num);
  const sign = num < 0 ? "-" : "";
  if (abs >= 1_00_00_000) {
    return `${sign}₹${(abs / 1_00_00_000).toFixed(1)}Cr`;
  }
  if (abs >= 1_00_000) {
    return `${sign}₹${(abs / 1_00_000).toFixed(1)}L`;
  }
  if (abs >= 1_000) {
    return `${sign}₹${(abs / 1_000).toFixed(abs >= 10_000 ? 0 : 1)}k`;
  }
  return `${sign}₹${Math.round(abs)}`;
}

/**
 * Converts a Decimal string into a JS number strictly for charting and progress ratios.
 */
export function decimalToNumber(value: string | number | null | undefined): number {
  if (value === null || value === undefined) return 0;
  const parsed = typeof value === "number" ? value : Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

/**
 * Validates and normalizes a positive currency input string to 2 decimal places (max 12 digits total).
 * Returns null if invalid or <= 0.
 */
export function normalizePositiveAmount(input: string): string | null {
  const cleaned = input.trim().replace(/,/g, "");
  if (!/^\d+(?:\.\d{1,2})?$/.test(cleaned)) {
    return null;
  }
  const [intPart = "0", decPart = ""] = cleaned.split(".");
  const trimmedInt = intPart.replace(/^0+(?=\d)/, "");
  if (trimmedInt.length > 10) {
    return null;
  }
  const paddedDec = (decPart + "00").slice(0, 2);
  if (/^0+$/.test(trimmedInt) && paddedDec === "00") {
    return null;
  }
  return `${trimmedInt}.${paddedDec}`;
}

export function formatIstDate(isoString: string | null | undefined): string {
  if (!isoString) return "";
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return "";
  return IST_DATE_FORMATTER.format(date);
}

export function formatIstDateTime(isoString: string | null | undefined): string {
  if (!isoString) return "";
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return "";
  return IST_DATE_TIME_FORMATTER.format(date);
}

export function formatMonthYear(year: number, month: number): string {
  const date = new Date(Date.UTC(year, month - 1, 15));
  return IST_MONTH_YEAR_FORMATTER.format(date);
}

export function formatElapsedSeconds(totalSeconds: number): string {
  const mins = Math.floor(totalSeconds / 60);
  const secs = totalSeconds % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
