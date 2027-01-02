"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { ArrowRight, FileStack, FileText, ShieldCheck } from "lucide-react";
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

export default function OverviewPage() {
  const { activeOrg, activeOrgId } = useWorkspace();
  const [invoices, setInvoices] = useState<InvoiceSummary[]>([]);
  const [clients, setClients] = useState<ClientResponse[]>([]);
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
      api.listInvoices(activeOrgId, { limit: 25 }),
      api.listClients(activeOrgId, { limit: 50 }),
    ])
      .then(([invRes, cliRes]) => {
        if (cancelled) return;
        setInvoices(invRes.invoices);
        setClients(cliRes.clients);
      })
      .catch(() => {
        if (cancelled) return;
        setInvoices([]);
        setClients([]);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeOrgId]);

  const needsReviewCount = invoices.filter(
    (inv) => inv.status === "needs_review"
  ).length;
  const highRiskCount = invoices.filter(
    (inv) =>
      inv.status === "needs_review" &&
      inv.routing_outcome === "high_risk_review"
  ).length;
  const autoEligibleCount = invoices.filter(
    (inv) =>
      inv.status === "needs_review" &&
      inv.routing_outcome === "auto_approval_eligible"
  ).length;

  const clientMap = new Map(clients.map((c) => [c.id, c.name]));

  return (
    <div className="mx-auto max-w-[1320px] px-5 py-7 sm:px-8">
      {/* Forest-Green Audit Desk Hero */}
      <section className="rounded-[14px] bg-[#0C291E] px-6 py-7 text-[#FBF9F5] sm:px-8">
        <div className="flex flex-col justify-between gap-6 md:flex-row md:items-end">
          <div>
            <div className="text-[11px] font-medium uppercase tracking-[0.1em] text-[#C7F464]">
              Audit Desk — Overview
            </div>
            <h1 className="font-editorial mt-2 text-[34px] font-normal leading-tight text-[#FBF9F5] sm:text-[40px]">
              {activeOrg ? activeOrg.organization_name : "BillBridge Audit Desk"}
            </h1>
            <p className="mt-2 max-w-2xl text-[14px] leading-relaxed text-[#B8CCC3]">
              AI proposes structured invoice fields. Deterministic GST rules
              validate math and compliance. Accountants make every final
              approval decision.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2.5">
            <Link href="/documents">
              <Button variant="accent">
                <FileStack className="h-4 w-4" />
                Upload documents
              </Button>
            </Link>
            <Link href="/invoices">
              <Button
                variant="secondary"
                className="border-[#1E543E] bg-[#113527] text-[#FBF9F5] hover:bg-[#164432]"
              >
                Review queue
                <ArrowRight className="h-4 w-4" />
              </Button>
            </Link>
          </div>
        </div>
      </section>

      {/* KPI Strip */}
      <section className="mt-6 grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Card className="p-4">
          <Eyebrow>Needs Review</Eyebrow>
          <div className="font-tabular mt-2 text-[26px] font-medium text-[#161A17]">
            {activeOrgId ? needsReviewCount : "—"}
          </div>
          <div className="mt-1 text-[12px] text-[#626962]">
            Awaiting accountant decision
          </div>
        </Card>
        <Card className="p-4">
          <Eyebrow>High-Risk Review</Eyebrow>
          <div className="font-tabular mt-2 text-[26px] font-medium text-[#C2362F]">
            {activeOrgId ? highRiskCount : "—"}
          </div>
          <div className="mt-1 text-[12px] text-[#626962]">
            Blocking findings or low grounding
          </div>
        </Card>
        <Card className="p-4">
          <Eyebrow>Auto-Approval Eligible</Eyebrow>
          <div className="font-tabular mt-2 text-[26px] font-medium text-[#0F5C48]">
            {activeOrgId ? autoEligibleCount : "—"}
          </div>
          <div className="mt-1 text-[12px] text-[#626962]">
            Still requires explicit sign-off
          </div>
        </Card>
        <Card className="p-4">
          <Eyebrow>Active Clients</Eyebrow>
          <div className="font-tabular mt-2 text-[26px] font-medium text-[#161A17]">
            {activeOrgId ? clients.length : "—"}
          </div>
          <div className="mt-1 text-[12px] text-[#626962]">
            Organization-scoped GST entities
          </div>
        </Card>
      </section>

      {/* Priority Review Queue */}
      <section className="mt-8">
        <div className="mb-3 flex items-center justify-between">
          <div>
            <Eyebrow>Priority Queue</Eyebrow>
            <h2 className="font-editorial mt-0.5 text-[24px] font-normal text-[#161A17]">
              Recent invoices
            </h2>
          </div>
          <Link
            href="/invoices"
            className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[#0F5C48] hover:underline"
          >
            View all invoices
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>

        <SessionGate
          icon={<ShieldCheck className="h-5 w-5" />}
          unauthenticatedTitle="Sign in to load your organization ledger"
          unauthenticatedDescription="BillBridge enforces strict PostgreSQL Row-Level Security per organization. Sign in from the sidebar to inspect live clients, uploaded documents, and invoices."
        >
          {loading ? (
            <Card className="p-8 text-center text-[13.5px] text-[#626962]">
              Loading organization queue...
            </Card>
          ) : invoices.length === 0 ? (
          <EmptyState
            icon={<FileText className="h-5 w-5" />}
            title="No invoices in this organization yet"
            description="Create a client and upload a PDF, JPG, or PNG invoice to start preprocessing, extraction, grounding, and deterministic GST validation."
            action={
              <Link href="/documents">
                <Button variant="primary">Upload first invoice</Button>
              </Link>
            }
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
                    <th className="px-4 py-3 text-right">Grand Total</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#E7E4DC]">
                  {invoices.slice(0, 8).map((inv) => {
                    const pill = getInvoiceStatusPresentation(
                      inv.status,
                      inv.routing_outcome
                    );
                    return (
                      <tr
                        key={inv.id}
                        className="hover:bg-[#FBF9F5] bb-transition-panel"
                      >
                        <td className="px-4 py-3">
                          <Link
                            href={`/invoices/${inv.id}`}
                            className="font-tabular font-medium text-[#0F5C48] hover:underline"
                          >
                            {inv.invoice_number || inv.id.slice(0, 8)}
                          </Link>
                        </td>
                        <td className="px-4 py-3">
                          <div className="font-medium text-[#161A17]">
                            {inv.supplier_name || "Unparsed supplier"}
                          </div>
                          {inv.supplier_gstin && (
                            <div className="font-tabular text-[11.5px] text-[#626962]">
                              {inv.supplier_gstin}
                            </div>
                          )}
                        </td>
                        <td className="px-4 py-3 text-[#434943]">
                          {clientMap.get(inv.client_id) ||
                            inv.client_id.slice(0, 8)}
                        </td>
                        <td className="font-tabular px-4 py-3 text-[#434943]">
                          {formatShortDate(inv.invoice_date)}
                        </td>
                        <td className="px-4 py-3">
                          <StatusPill label={pill.label} tone={pill.tone} />
                        </td>
                        <td className="font-tabular px-4 py-3 text-right font-medium text-[#161A17]">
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
      </section>
    </div>
  );
}
