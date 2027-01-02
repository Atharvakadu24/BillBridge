"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  FileText,
  RefreshCw,
  Search,
} from "lucide-react";
import { SessionGate } from "@/components/auth/SessionGate";
import { useWorkspace } from "@/components/providers/WorkspaceProvider";
import {
  Button,
  Card,
  EmptyState,
  Eyebrow,
  StatusPill,
} from "@/components/ui/primitives";
import { api, ApiError } from "@/lib/api/client";
import type { ClientResponse, InvoiceSummary } from "@/lib/api/types";
import {
  formatPaiseToInr,
  formatShortDate,
  getInvoiceStatusPresentation,
} from "@/lib/format";

const PAGE_SIZE = 25;

const STATUS_TABS = [
  { key: "", label: "All" },
  { key: "high_risk_review", label: "High-Risk Review" },
  { key: "needs_review", label: "Needs Review" },
  { key: "auto_approval_eligible", label: "Auto-Approval Eligible" },
  { key: "approved", label: "Approved" },
  { key: "rejected", label: "Rejected" },
] as const;

export default function InvoicesPage() {
  const { activeOrgId } = useWorkspace();
  const [invoices, setInvoices] = useState<InvoiceSummary[]>([]);
  const [clients, setClients] = useState<ClientResponse[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [clientFilter, setClientFilter] = useState<string>("");
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const requestSeq = useRef(0);

  const loadInvoices = useCallback(async () => {
    const seq = ++requestSeq.current;
    if (!activeOrgId) {
      setInvoices([]);
      setClients([]);
      setLoadError(null);
      setLoading(false);
      return;
    }

    setLoading(true);
    setLoadError(null);

    const [invOutcome, cliOutcome] = await Promise.allSettled([
      api.listInvoices(activeOrgId, {
        clientId: clientFilter || undefined,
        status: statusFilter || undefined,
        limit: PAGE_SIZE,
        offset,
      }),
      api.listClients(activeOrgId, { includeArchived: true, limit: 100 }),
    ]);

    if (seq !== requestSeq.current) return;

    if (invOutcome.status === "fulfilled") {
      setInvoices(invOutcome.value.invoices);
    } else {
      setInvoices([]);
      const err = invOutcome.reason;
      setLoadError(
        err instanceof ApiError ? err.message : "Unable to load invoices."
      );
    }

    if (cliOutcome.status === "fulfilled") {
      setClients(cliOutcome.value.clients);
    } else {
      setClients([]);
    }

    setLoading(false);
  }, [activeOrgId, clientFilter, statusFilter, offset]);

  useEffect(() => {
    setOffset(0);
  }, [activeOrgId, clientFilter, statusFilter]);

  useEffect(() => {
    setInvoices([]);
    void loadInvoices();
  }, [loadInvoices]);

  const clientMap = useMemo(
    () => new Map(clients.map((c) => [c.id, c.name])),
    [clients]
  );

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return invoices;
    return invoices.filter(
      (inv) =>
        (inv.invoice_number ?? "").toLowerCase().includes(q) ||
        (inv.supplier_name ?? "").toLowerCase().includes(q) ||
        (inv.supplier_gstin ?? "").toLowerCase().includes(q)
    );
  }, [invoices, search]);

  const hasNextPage = invoices.length === PAGE_SIZE;
  const hasPrevPage = offset > 0;

  return (
    <div className="mx-auto max-w-[1320px] px-5 py-7 sm:px-8">
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-end">
        <div>
          <Eyebrow>Ledger Queue</Eyebrow>
          <h1 className="font-editorial mt-1 text-[34px] font-normal leading-tight text-[#161A17]">
            Invoices
          </h1>
          <p className="mt-1 text-[13.5px] text-[#626962]">
            Filter canonical invoices by client, validation state, and review
            status across your organization.
          </p>
        </div>
        <Link href="/documents">
          <Button variant="primary">Upload invoices</Button>
        </Link>
      </div>

      {/* Filters */}
      <Card className="mt-6 space-y-3 p-3.5">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-[#626962]" />
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Filter loaded page by invoice #, supplier, or GSTIN..."
              className="h-9 w-full rounded-[8px] border border-[#E7E4DC] bg-[#FBF9F5] pr-3 pl-9 text-[13px] focus:border-[#0F5C48] focus:bg-white focus:outline-none"
            />
          </div>
          <select
            aria-label="Filter by client"
            value={clientFilter}
            onChange={(e) => setClientFilter(e.target.value)}
            className="h-9 rounded-[8px] border border-[#E7E4DC] bg-[#FBF9F5] px-3 text-[13px] text-[#161A17] focus:border-[#0F5C48] focus:outline-none"
          >
            <option value="">All clients</option>
            {clients.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {STATUS_TABS.map((tab) => {
            const active = statusFilter === tab.key;
            return (
              <button
                key={tab.key || "all"}
                type="button"
                onClick={() => setStatusFilter(tab.key)}
                className={`rounded-full border px-3 py-1 text-[12px] font-medium bb-transition-panel ${
                  active
                    ? "border-[#0C291E] bg-[#0C291E] text-[#FBF9F5]"
                    : "border-[#E7E4DC] bg-[#FBF9F5] text-[#434943] hover:bg-[#F5F2EA]"
                }`}
              >
                {tab.label}
              </button>
            );
          })}
        </div>
      </Card>

      <div className="mt-5">
        <SessionGate
          icon={<FileText className="h-5 w-5" />}
          unauthenticatedTitle="Sign in to inspect organization invoices"
          unauthenticatedDescription="Sign in from the sidebar to review extracted invoices, run revalidation, and record approval decisions."
        >
          {loading ? (
            <Card className="p-8 text-center text-[13.5px] text-[#626962]">
              Loading invoices...
            </Card>
          ) : loadError ? (
            <EmptyState
              icon={<AlertTriangle className="h-5 w-5 text-[#B76F0F]" />}
              title="Unable to load invoices"
              description={loadError}
              action={
                <Button variant="secondary" onClick={() => void loadInvoices()}>
                  <RefreshCw className="h-4 w-4" />
                  Retry
                </Button>
              }
            />
          ) : filtered.length === 0 ? (
            <EmptyState
              icon={<FileText className="h-5 w-5" />}
              title="No invoices match the current filters"
              description="Upload a document under Documents or adjust your status/client filters."
            />
          ) : (
            <Card className="overflow-hidden">
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left text-[13px]">
                  <thead>
                    <tr className="border-b border-[#E7E4DC] bg-[#FBF9F5] text-[11px] font-medium uppercase tracking-[0.06em] text-[#626962]">
                      <th className="px-4 py-3">Invoice #</th>
                      <th className="px-4 py-3">Supplier &amp; GSTIN</th>
                      <th className="px-4 py-3">Client</th>
                      <th className="px-4 py-3">Date</th>
                      <th className="px-4 py-3">Validation</th>
                      <th className="px-4 py-3">Review Status</th>
                      <th className="px-4 py-3">Ver</th>
                      <th className="px-4 py-3 text-right">Grand Total</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#E7E4DC]">
                    {filtered.map((inv) => {
                      const pill = getInvoiceStatusPresentation(
                        inv.status,
                        inv.routing_outcome
                      );
                      return (
                        <tr
                          key={inv.id}
                          className="hover:bg-[#FBF9F5] bb-transition-panel"
                        >
                          <td className="px-4 py-3.5">
                            <Link
                              href={`/invoices/${inv.id}`}
                              className="font-tabular font-medium text-[#0F5C48] hover:underline"
                            >
                              {inv.invoice_number || inv.id.slice(0, 8)}
                            </Link>
                          </td>
                          <td className="px-4 py-3.5">
                            <div className="font-medium text-[#161A17]">
                              {inv.supplier_name || "Unparsed supplier"}
                            </div>
                            {inv.supplier_gstin && (
                              <div className="font-tabular text-[11.5px] text-[#626962]">
                                {inv.supplier_gstin}
                              </div>
                            )}
                          </td>
                          <td className="px-4 py-3.5 text-[#434943]">
                            {clientMap.get(inv.client_id) ||
                              inv.client_id.slice(0, 8)}
                          </td>
                          <td className="font-tabular px-4 py-3.5 text-[#434943]">
                            {formatShortDate(inv.invoice_date)}
                          </td>
                          <td className="px-4 py-3.5">
                            <StatusPill
                              label={inv.validation_status}
                              tone={
                                inv.validation_status === "invalid"
                                  ? "error"
                                  : inv.validation_status === "valid"
                                    ? "success"
                                    : "warning"
                              }
                            />
                          </td>
                          <td className="px-4 py-3.5">
                            <StatusPill label={pill.label} tone={pill.tone} />
                          </td>
                          <td className="font-tabular px-4 py-3.5 text-[#626962]">
                            v{inv.version}
                          </td>
                          <td className="font-tabular px-4 py-3.5 text-right font-medium text-[#161A17]">
                            {formatPaiseToInr(
                              inv.grand_total_paise,
                              inv.currency ?? "INR"
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {(hasPrevPage || hasNextPage) && (
                <div className="flex items-center justify-between border-t border-[#E7E4DC] bg-[#FBF9F5] px-4 py-2.5 text-[12.5px] text-[#626962]">
                  <span className="font-tabular">
                    Showing {offset + 1}–{offset + invoices.length}
                  </span>
                  <div className="flex items-center gap-2">
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={!hasPrevPage}
                      onClick={() =>
                        setOffset((prev) => Math.max(0, prev - PAGE_SIZE))
                      }
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                      Previous
                    </Button>
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={!hasNextPage}
                      onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
                    >
                      Next
                      <ChevronRight className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
              )}
            </Card>
          )}
        </SessionGate>
      </div>
    </div>
  );
}
