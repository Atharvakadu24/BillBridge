import type { ClientResponse, InvoiceSummary } from "@/lib/api/types";

export interface DashboardMetrics {
  totalInvoices: number;
  pendingReviewCount: number;
  highRiskPendingCount: number;
  autoEligiblePendingCount: number;
  invalidCount: number;
  approvedCount: number;
  rejectedCount: number;
  activeClientsCount: number;
  invoicesComplete: boolean;
  clientsComplete: boolean;
}

export function deriveDashboardMetrics(
  invoices: InvoiceSummary[],
  clients: ClientResponse[],
  options: { invoicesComplete?: boolean; clientsComplete?: boolean } = {}
): DashboardMetrics {
  let pendingReviewCount = 0;
  let highRiskPendingCount = 0;
  let autoEligiblePendingCount = 0;
  let invalidCount = 0;
  let approvedCount = 0;
  let rejectedCount = 0;

  for (const inv of invoices) {
    if (inv.validation_status === "invalid") {
      invalidCount += 1;
    }
    if (inv.status === "approved") {
      approvedCount += 1;
    } else if (inv.status === "rejected") {
      rejectedCount += 1;
    } else if (inv.status === "needs_review") {
      pendingReviewCount += 1;
      if (inv.routing_outcome === "high_risk_review") {
        highRiskPendingCount += 1;
      } else if (inv.routing_outcome === "auto_approval_eligible") {
        autoEligiblePendingCount += 1;
      }
    }
  }

  const activeClientsCount = clients.filter((c) => c.archived_at === null).length;

  return {
    totalInvoices: invoices.length,
    pendingReviewCount,
    highRiskPendingCount,
    autoEligiblePendingCount,
    invalidCount,
    approvedCount,
    rejectedCount,
    activeClientsCount,
    invoicesComplete: options.invoicesComplete ?? true,
    clientsComplete: options.clientsComplete ?? true,
  };
}

function priorityRank(inv: InvoiceSummary): number {
  if (inv.validation_status === "invalid") return 0;
  if (inv.routing_outcome === "high_risk_review") return 1;
  if (inv.routing_outcome === "manual_review_required") return 2;
  if (inv.routing_outcome === "auto_approval_eligible") return 3;
  return 4;
}

export function getPriorityReviewQueue(
  invoices: InvoiceSummary[],
  limit = 8
): InvoiceSummary[] {
  return invoices
    .filter((inv) => inv.status === "needs_review")
    .sort((a, b) => {
      const rankDiff = priorityRank(a) - priorityRank(b);
      if (rankDiff !== 0) return rankDiff;
      return b.updated_at.localeCompare(a.updated_at);
    })
    .slice(0, limit);
}

export function getAttentionIndicator(inv: InvoiceSummary): {
  label: string;
  tone: "error" | "warning" | "lime" | "neutral";
} {
  if (inv.validation_status === "invalid") {
    return { label: "Validation failed", tone: "error" };
  }
  if (inv.routing_outcome === "high_risk_review") {
    return { label: "High-risk review", tone: "error" };
  }
  if (inv.has_manual_corrections) {
    return { label: "Manual edits", tone: "warning" };
  }
  if (inv.routing_outcome === "auto_approval_eligible") {
    return { label: "Ready for sign-off", tone: "lime" };
  }
  return { label: "Manual review", tone: "warning" };
}

export function formatBoundedCount(count: number, isComplete: boolean): string {
  return isComplete ? String(count) : `${count}+`;
}
