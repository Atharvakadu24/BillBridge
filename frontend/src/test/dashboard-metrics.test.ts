import { describe, expect, it } from "vitest";
import type { ClientResponse, InvoiceSummary } from "@/lib/api/types";
import {
  deriveDashboardMetrics,
  formatBoundedCount,
  getAttentionIndicator,
  getPriorityReviewQueue,
} from "@/lib/dashboard/metrics";
import { formatPaiseToInr } from "@/lib/format";

function makeInvoice(overrides: Partial<InvoiceSummary>): InvoiceSummary {
  return {
    id: "inv-1",
    org_id: "org-1",
    client_id: "cli-1",
    document_id: "doc-1",
    status: "needs_review",
    version: 1,
    routing_outcome: "manual_review_required",
    validation_status: "warning",
    has_manual_corrections: false,
    supplier_name: "Supplier",
    supplier_gstin: "29AAACK1234F1Z5",
    invoice_number: "INV-001",
    invoice_date: "2027-01-01",
    grand_total_paise: 10000,
    currency: "INR",
    created_at: "2027-01-01T00:00:00Z",
    updated_at: "2027-01-01T00:00:00Z",
    ...overrides,
  };
}

function makeClient(overrides: Partial<ClientResponse>): ClientResponse {
  return {
    id: "cli-1",
    org_id: "org-1",
    name: "Meridian Retail",
    gstin: "29AAACM1122K1Z5",
    state_code: "29",
    ledger_mapping: {},
    archived_at: null,
    created_at: "2027-01-01T00:00:00Z",
    ...overrides,
  };
}

describe("Dashboard metrics, priority queue, and INR formatting", () => {
  it("derives exact counts without double-counting", () => {
    const invoices: InvoiceSummary[] = [
      makeInvoice({
        id: "1",
        status: "needs_review",
        routing_outcome: "high_risk_review",
        validation_status: "invalid",
      }),
      makeInvoice({
        id: "2",
        status: "needs_review",
        routing_outcome: "auto_approval_eligible",
        validation_status: "valid",
      }),
      makeInvoice({
        id: "3",
        status: "approved",
        routing_outcome: "auto_approval_eligible",
        validation_status: "valid",
      }),
      makeInvoice({
        id: "4",
        status: "rejected",
        routing_outcome: "high_risk_review",
        validation_status: "invalid",
      }),
    ];
    const clients: ClientResponse[] = [
      makeClient({ id: "c1", archived_at: null }),
      makeClient({ id: "c2", archived_at: "2027-01-01T00:00:00Z" }),
    ];

    const m = deriveDashboardMetrics(invoices, clients, {
      invoicesComplete: true,
      clientsComplete: true,
    });

    expect(m.totalInvoices).toBe(4);
    expect(m.pendingReviewCount).toBe(2);
    expect(m.highRiskPendingCount).toBe(1);
    expect(m.autoEligiblePendingCount).toBe(1);
    expect(m.invalidCount).toBe(2);
    expect(m.approvedCount).toBe(1);
    expect(m.rejectedCount).toBe(1);
    expect(m.activeClientsCount).toBe(1);
    expect(formatBoundedCount(m.totalInvoices, true)).toBe("4");
    expect(formatBoundedCount(500, false)).toBe("500+");
  });

  it("prioritizes invalid and high-risk needs_review invoices and excludes finalized ones", () => {
    const queue = getPriorityReviewQueue([
      makeInvoice({
        id: "auto",
        status: "needs_review",
        routing_outcome: "auto_approval_eligible",
        validation_status: "valid",
      }),
      makeInvoice({
        id: "approved",
        status: "approved",
        validation_status: "valid",
      }),
      makeInvoice({
        id: "invalid",
        status: "needs_review",
        routing_outcome: "manual_review_required",
        validation_status: "invalid",
      }),
      makeInvoice({
        id: "high",
        status: "needs_review",
        routing_outcome: "high_risk_review",
        validation_status: "warning",
      }),
    ]);

    expect(queue.map((i) => i.id)).toEqual(["invalid", "high", "auto"]);
    expect(getAttentionIndicator(queue[0])).toEqual({
      label: "Validation failed",
      tone: "error",
    });
    expect(getAttentionIndicator(queue[2])).toEqual({
      label: "Ready for sign-off",
      tone: "lime",
    });
  });

  it("formats integer paise to Indian INR without floating-point drift", () => {
    expect(formatPaiseToInr(4554800)).toBe("₹45,548.00");
    expect(formatPaiseToInr(12862050)).toBe("₹1,28,620.50");
    expect(formatPaiseToInr(-505)).toBe("-₹5.05");
    expect(formatPaiseToInr(null)).toBe("—");
  });
});
