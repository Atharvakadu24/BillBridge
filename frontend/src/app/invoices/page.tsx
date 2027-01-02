"use client";

import React, { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { FileText, Search } from "lucide-react";
import { SessionGate } from "@/components/auth/SessionGate";
import { useWorkspace } from "@/components/providers/WorkspaceProvider";
import {
  Button,
  Card,
  EmptyState,
  Eyebrow,
  StatusPill,
} from "@/components/ui/primitives";
import { api } from "@/lib/api/client";
import type { ClientResponse, InvoiceSummary } from "@/lib/api/types";
import {
  formatPaiseToInr,
  formatShortDate,
  getInvoiceStatusPresentation,
} from "@/lib/format";

const STATUS_TABS = [
  { key: "", label: "All" },
  { key: "needs_review", label: "Needs Review" },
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
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    setInvoices([]);
    setClients([]);
    if (!activeOrgId) {
      return;
    }
    let cancelled = false;
    setLoading(true);
    Promise.all([
      api.listInvoices(activeOrgId, {
        clientId: clientFilter || undefined,
        status: statusFilter || undefined,
        limit: 100,
      }),
      api.listClients(activeOrgId, { includeArchived: true, limit: 100 }),
    ])
      .then(([invRes, cliRes]) => {
        if (cancelled) return;
        setInvoices(invRes.invoices);
        setClients(cliRes.clients);
      })
      .catch(() => {
        if (cancelled) return;
        setInvoices([]);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeOrgId, clientFilter, statusFilter]);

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
              placeholder="Search invoice number, supplier, or GSTIN..."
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
                    <th className="px-4 py-3">Status</th>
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
          </Card>
          )}
        </SessionGate>
      </div>
    </div>
  );
}
