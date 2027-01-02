function formatIndianInteger(digits: string): string {
  if (digits.length <= 3) return digits;
  const lastThree = digits.slice(-3);
  const rest = digits.slice(0, -3);
  const grouped = rest.replace(/\B(?=(\d{2})+(?!\d))/g, ",");
  return `${grouped},${lastThree}`;
}

export function formatPaiseToInr(
  paise: number | null | undefined,
  currency = "INR"
): string {
  if (paise === null || paise === undefined || !Number.isInteger(paise)) {
    return "—";
  }
  const sign = paise < 0 ? "-" : "";
  const absStr = String(Math.abs(paise)).padStart(3, "0");
  const wholeDigits = absStr.slice(0, -2);
  const fracDigits = absStr.slice(-2);
  const symbol = !currency || currency === "INR" ? "₹" : `${currency} `;
  return `${sign}${symbol}${formatIndianInteger(wholeDigits)}.${fracDigits}`;
}

export function paiseToDecimalString(paise: number | null | undefined): string {
  if (paise === null || paise === undefined || Number.isNaN(paise)) {
    return "";
  }
  const sign = paise < 0 ? "-" : "";
  const abs = Math.abs(paise);
  const whole = Math.floor(abs / 100);
  const frac = String(abs % 100).padStart(2, "0");
  return `${sign}${whole}.${frac}`;
}

export function decimalStringToPaise(value: string): number | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  const match = /^(-?)(\d+)(?:\.(\d{1,2}))?$/.exec(trimmed);
  if (!match) return null;
  const sign = match[1] === "-" ? -1 : 1;
  const whole = Number.parseInt(match[2], 10);
  const frac = Number.parseInt((match[3] ?? "").padEnd(2, "0"), 10);
  return sign * (whole * 100 + frac);
}

export function formatShortDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toISOString().slice(0, 10);
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString("en-IN", {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export type StatusTone = "neutral" | "success" | "warning" | "error" | "lime" | "forest";

export function getInvoiceStatusPresentation(
  status: string,
  routingOutcome?: string
): { label: string; tone: StatusTone } {
  if (status === "approved") {
    return { label: "Approved (Final)", tone: "success" };
  }
  if (status === "rejected") {
    return { label: "Rejected (Final)", tone: "error" };
  }
  if (
    status === "high_risk_review" ||
    routingOutcome === "high_risk_review" ||
    routingOutcome === "incomplete_or_high_risk"
  ) {
    return { label: "High-Risk Review", tone: "error" };
  }
  if (
    status === "auto_approval_eligible" ||
    routingOutcome === "auto_approval_eligible"
  ) {
    return { label: "Auto-Approval Eligible", tone: "lime" };
  }
  return { label: "Needs Review", tone: "warning" };
}

export function normalizeDecimalInput(value: string): string | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  if (!/^-?\d+(?:\.\d{1,4})?$/.test(trimmed)) return null;
  return trimmed;
}
