"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  ArrowRight,
  Building2,
  CheckCircle2,
  FileStack,
  FileText,
  RefreshCw,
  ShieldCheck,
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
  deriveDashboardMetrics,
  formatBoundedCount,
  getAttentionIndicator,
  getPriorityReviewQueue,
} from "@/lib/dashboard/metrics";
import { formatPaiseToInr, formatShortDate } from "@/lib/format";

const PAGE_LIMIT = 100;
const MAX_PAGES = 5;

async function fetchAllPages<T>(
  fetchPage: (limit: number, offset: number) => Promise<T[]>
): Promise<{ items: T[]; complete: boolean }> {
  const items: T[] = [];
  for (let page = 0; page < MAX_PAGES; page += 1) {
    const batch = await fetchPage(PAGE_LIMIT, page * PAGE_LIMIT);
    items.push(...batch);
    if (batch.length < PAGE_LIMIT) {
      return { items, complete: true };
    }
  }
  return { items, complete: false };
}

export default function OverviewPage() {
  const { activeOrg, activeOrgId } = useWorkspace();

  const [invoices, setInvoices] = useState<InvoiceSummary[]>([]);
  const [invoicesComplete, setInvoicesComplete] = useState(true);
  const [invoicesError, setInvoicesError] = useState<string | null>(null);

  const [clients, setClients] = useState<ClientResponse[]>([]);
  const [clientsComplete, setClientsComplete] = useState(true);
  const [clientsError, setClientsError] = useState<string | null>(null);

  const [loading, setLoading] = useState(false);
  const requestSeq = useRef(0);

  const loadDashboard = useCallback(async () => {
    const seq = ++requestSeq.current;
    if (!activeOrgId) {
      setInvoices([]);
      setClients([]);
      setInvoicesError(null);
      setClientsError(null);
      setLoading(false);
      return;
    }

    setLoading(true);
    setInvoicesError(null);
    setClientsError(null);

    const [invOutcome, cliOutcome] = await Promise.allSettled([
      fetchAllPages((limit, offset) =>
        api
          .listInvoices(activeOrgId, { limit, offset })
          .then((res) => res.invoices)
      ),
      fetchAllPages((limit, offset) =>
        api
          .listClients(activeOrgId, {
            includeArchived: false,
            limit,
            offset,
          })
          .then((res) => res.clients)
      ),
    ]);

    if (seq !== requestSeq.current) return;

    if (invOutcome.status === "fulfilled") {
      setInvoices(invOutcome.value.items);
      setInvoicesComplete(invOutcome.value.complete);
    } else {
      setInvoices([]);
      setInvoicesComplete(true);
      const err = invOutcome.reason;
      setInvoicesError(
        err instanceof ApiError
          ? err.message
          : "Unable to load organization invoices."
      );
    }

    if (cliOutcome.status === "fulfilled") {
      setClients(cliOutcome.value.items);
      setClientsComplete(cliOutcome.value.complete);
    } else {
      setClients([]);
      setClientsComplete(true);
      const err = cliOutcome.reason;
      setClientsError(
        err instanceof ApiError
          ? err.message
          : "Unable to load organization clients."
      );
    }

    setLoading(false);
  }, [activeOrgId]);

  useEffect(() => {
    setInvoices([]);
    setClients([]);
    setInvoicesError(null);
    setClientsError(null);
    void loadDashboard();
  }, [loadDashboard]);

  const metrics = useMemo(
    () =>
      deriveDashboardMetrics(invoices, clients, {
        invoicesComplete,
        clientsComplete,
      }),
    [invoices, clients, invoicesComplete, clientsComplete]
  );

  const priorityQueue = useMemo(
    () => getPriorityReviewQueue(invoices, 8),
    [invoices]
  );

  const clientMap = useMemo(
    () => new Map(clients.map((c) => [c.id, c.name])),
    [clients]
  );

  const todayLabel = useMemo(
    () =>
      new Date().toLocaleDateString("en-IN", {
        year: "numeric",
        month: "short",
        day: "2-digit",
      }),
    []
  );

  return (
    <div className="mx-auto max-w-[1320px] px-5 py-7 sm:px-8">
      {/* Forest-Green Audit Desk Hero */}
      <section className="rounded-[14px] bg-[#0C291E] px-6 py-7 text-[#FBF9F5] sm:px-8">
        <div className="flex flex-col justify-between gap-6 md:flex-row md:items-end">
          <div>
            <div className="flex flex-wrap items-center gap-2.5 text-[11px] font-medium uppercase tracking-[0.1em] text-[#C7F464]">
              <span>Audit Desk — Overview</span>
              <span className="text-[#8AA69A]">·</span>
              <span className="font-tabular text-[#B8CCC3]">{todayLabel}</span>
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
            {activeOrgId && (
              <Button
                variant="secondary"
                onClick={() => void loadDashboard()}
                disabled={loading}
                className="border-[#1E543E] bg-[#113527] text-[#FBF9F5] hover:bg-[#164432]"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
                />
                Refresh
              </Button>
            )}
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

      <div className="mt-6">
        <SessionGate
          icon={<ShieldCheck className="h-5 w-5" />}
          unauthenticatedTitle="Sign in to load your organization ledger"
          unauthenticatedDescription="BillBridge enforces strict PostgreSQL Row-Level Security per organization. Sign in from the sidebar to inspect live clients, uploaded documents, and invoices."
        >
          {/* Partial or Full API Failure Banner */}
          {(invoicesError || clientsError) && (
            <div
              role="alert"
              className="mb-5 flex flex-col justify-between gap-3 rounded-[10px] border border-[#F2D7AE] bg-[#FEF7EC] px-4 py-3 text-[13px] text-[#B76F0F] sm:flex-row sm:items-center"
            >
              <div className="flex items-center gap-2">
                <AlertTriangle className="h-4 w-4 shrink-0" />
                <span>
                  {invoicesError && clientsError
                    ? `Failed to load dashboard data: ${invoicesError}`
                    : invoicesError
                      ? `Invoices unavailable: ${invoicesError}`
                      : `Clients unavailable: ${clientsError}`}
                </span>
              </div>
              <Button
                size="sm"
                variant="secondary"
                onClick={() => void loadDashboard()}
              >
                <RefreshCw className="h-3.5 w-3.5" />
                Retry
              </Button>
            </div>
          )}

          {/* KPI Strip */}
          <section
            aria-label="Key metrics"
            className="grid grid-cols-2 gap-4 lg:grid-cols-4"
          >
            <Card className="p-4">
              <Eyebrow>Pending Reviews</Eyebrow>
              <div className="font-tabular mt-2 text-[26px] font-medium text-[#161A17]">
                {loading
                  ? "…"
                  : invoicesError
                    ? "Unavailable"
                    : formatBoundedCount(
                        metrics.pendingReviewCount,
                        metrics.invoicesComplete
                      )}
              </div>
              <div className="mt-1 text-[12px] text-[#626962]">
                {invoicesError
                  ? "Invoice API failed"
                  : `${metrics.highRiskPendingCount} high-risk · ${metrics.autoEligiblePendingCount} eligible`}
              </div>
            </Card>

            <Card className="p-4">
              <Eyebrow>Invalid Invoices</Eyebrow>
              <div
                className={`font-tabular mt-2 text-[26px] font-medium ${
                  metrics.invalidCount > 0 && !invoicesError
                    ? "text-[#C2362F]"
                    : "text-[#161A17]"
                }`}
              >
                {loading
                  ? "…"
                  : invoicesError
                    ? "Unavailable"
                    : formatBoundedCount(
                        metrics.invalidCount,
                        metrics.invoicesComplete
                      )}
              </div>
              <div className="mt-1 text-[12px] text-[#626962]">
                Failed deterministic GST/math rules
              </div>
            </Card>

            <Card className="p-4">
              <Eyebrow>Approved / Total</Eyebrow>
              <div className="font-tabular mt-2 text-[26px] font-medium text-[#0F5C48]">
                {loading
                  ? "…"
                  : invoicesError
                    ? "Unavailable"
                    : `${formatBoundedCount(
                        metrics.approvedCount,
                        metrics.invoicesComplete
                      )} / ${formatBoundedCount(
                        metrics.totalInvoices,
                        metrics.invoicesComplete
                      )}`}
              </div>
              <div className="mt-1 text-[12px] text-[#626962]">
                {invoicesError
                  ? "Invoice API failed"
                  : `${metrics.rejectedCount} rejected${
                      metrics.invoicesComplete ? "" : " (first 500 loaded)"
                    }`}
              </div>
            </Card>

            <Card className="p-4">
              <Eyebrow>Active Clients</Eyebrow>
              <div className="font-tabular mt-2 text-[26px] font-medium text-[#161A17]">
                {loading
                  ? "…"
                  : clientsError
                    ? "Unavailable"
                    : formatBoundedCount(
                        metrics.activeClientsCount,
                        metrics.clientsComplete
                      )}
              </div>
              <div className="mt-1 text-[12px] text-[#626962]">
                Non-archived GST entities
              </div>
            </Card>
          </section>

          {/* Priority Review Queue */}
          <section className="mt-8">
            <div className="mb-3 flex items-center justify-between">
              <div>
                <Eyebrow>Priority Queue</Eyebrow>
                <h2 className="font-editorial mt-0.5 text-[24px] font-normal text-[#161A17]">
                  Invoices requiring review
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

            {loading ? (
              <Card className="p-8 text-center text-[13.5px] text-[#626962]">
                Loading priority review queue...
              </Card>
            ) : invoicesError ? (
              <EmptyState
                icon={<AlertTriangle className="h-5 w-5 text-[#B76F0F]" />}
                title="Unable to load review queue"
                description={invoicesError}
                action={
                  <Button
                    variant="secondary"
                    onClick={() => void loadDashboard()}
                  >
                    Retry
                  </Button>
                }
              />
            ) : metrics.totalInvoices === 0 ? (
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
            ) : priorityQueue.length === 0 ? (
              <EmptyState
                icon={<CheckCircle2 className="h-5 w-5 text-[#187A56]" />}
                title="No invoices awaiting review"
                description="All materialized invoices in this organization have been approved or rejected."
                action={
                  <Link href="/invoices">
                    <Button variant="secondary">Browse finalized ledger</Button>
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
                        <th className="px-4 py-3">Validation</th>
                        <th className="px-4 py-3">Attention</th>
                        <th className="px-4 py-3 text-right">Grand Total</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#E7E4DC]">
                      {priorityQueue.map((inv) => {
                        const attention = getAttentionIndicator(inv);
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
                            <td className="px-4 py-3">
                              <StatusPill
                                label={attention.label}
                                tone={attention.tone}
                              />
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
          </section>

          {/* Document Pipeline & Client Context */}
          <section className="mt-8 grid gap-5 lg:grid-cols-2">
            <Card className="flex flex-col justify-between p-5">
              <div>
                <Eyebrow>Document Intake &amp; Processing</Eyebrow>
                <h3 className="font-editorial mt-1 text-[22px] font-normal text-[#161A17]">
                  Pipeline status &amp; uploads
                </h3>
                <p className="mt-2 text-[13px] leading-relaxed text-[#626962]">
                  Historical document listing and background job-queue telemetry
                  are not yet exposed by the backend API, so in-flight document
                  counts are deferred rather than estimated.
                </p>
              </div>
              <div className="mt-5 flex flex-wrap items-center gap-2.5">
                <Link href="/documents">
                  <Button size="sm" variant="primary">
                    <FileStack className="h-3.5 w-3.5" />
                    Open Document Workspace
                  </Button>
                </Link>
                <Link href="/invoices">
                  <Button size="sm" variant="secondary">
                    View materialized invoices
                  </Button>
                </Link>
              </div>
            </Card>

            <Card className="flex flex-col justify-between p-5">
              <div>
                <div className="flex items-center justify-between">
                  <Eyebrow>Client Context</Eyebrow>
                  <Link
                    href="/clients"
                    className="inline-flex items-center gap-1 text-[12.5px] font-medium text-[#0F5C48] hover:underline"
                  >
                    Manage clients
                    <ArrowRight className="h-3.5 w-3.5" />
                  </Link>
                </div>
                <h3 className="font-editorial mt-1 text-[22px] font-normal text-[#161A17]">
                  Active GST entities
                </h3>
                {loading ? (
                  <p className="mt-3 text-[13px] text-[#626962]">
                    Loading clients...
                  </p>
                ) : clientsError ? (
                  <p className="mt-3 text-[13px] text-[#B76F0F]">
                    {clientsError}
                  </p>
                ) : clients.length === 0 ? (
                  <p className="mt-3 text-[13px] text-[#626962]">
                    No active clients registered in this organization yet.
                  </p>
                ) : (
                  <ul className="mt-3 divide-y divide-[#E7E4DC]">
                    {clients.slice(0, 4).map((c) => (
                      <li
                        key={c.id}
                        className="flex items-center justify-between py-2 text-[13px]"
                      >
                        <Link
                          href={`/clients/${c.id}`}
                          className="inline-flex items-center gap-2 font-medium text-[#0F5C48] hover:underline"
                        >
                          <Building2 className="h-3.5 w-3.5 text-[#626962]" />
                          {c.name}
                        </Link>
                        <span className="font-tabular text-[12px] text-[#626962]">
                          {c.gstin || c.state_code || "No GSTIN"}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </Card>
          </section>
        </SessionGate>
      </div>
    </div>
  );
}
