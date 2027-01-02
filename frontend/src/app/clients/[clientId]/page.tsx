"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import {
  AlertTriangle,
  Archive,
  ArrowLeft,
  FileStack,
  FileText,
  RefreshCw,
} from "lucide-react";
import { SessionGate } from "@/components/auth/SessionGate";
import { useWorkspace } from "@/components/providers/WorkspaceProvider";
import {
  Button,
  Card,
  ConfirmDialog,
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

export default function ClientDetailPage() {
  const params = useParams<{ clientId: string }>();
  const clientId = params?.clientId;
  const { activeOrgId, activeOrg } = useWorkspace();

  const [client, setClient] = useState<ClientResponse | null>(null);
  const [clientError, setClientError] = useState<string | null>(null);
  const [notFound, setNotFound] = useState(false);

  const [invoices, setInvoices] = useState<InvoiceSummary[]>([]);
  const [invoicesError, setInvoicesError] = useState<string | null>(null);

  const [loading, setLoading] = useState(true);
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [archiving, setArchiving] = useState(false);
  const [archiveError, setArchiveError] = useState<string | null>(null);
  const requestSeq = useRef(0);

  const canWrite =
    activeOrg?.role === "owner" || activeOrg?.role === "accountant";

  const loadData = useCallback(async () => {
    const seq = ++requestSeq.current;
    if (!activeOrgId || !clientId) {
      setClient(null);
      setInvoices([]);
      setClientError(null);
      setInvoicesError(null);
      setNotFound(false);
      setLoading(false);
      return;
    }

    setLoading(true);
    setClientError(null);
    setInvoicesError(null);
    setNotFound(false);

    const [cliOutcome, invOutcome] = await Promise.allSettled([
      api.getClient(activeOrgId, clientId),
      api.listInvoices(activeOrgId, { clientId, limit: 100 }),
    ]);

    if (seq !== requestSeq.current) return;

    if (cliOutcome.status === "fulfilled") {
      setClient(cliOutcome.value);
    } else {
      setClient(null);
      const err = cliOutcome.reason;
      if (err instanceof ApiError && err.status === 404) {
        setNotFound(true);
      } else {
        setClientError(
          err instanceof ApiError ? err.message : "Unable to load client."
        );
      }
    }

    if (invOutcome.status === "fulfilled") {
      setInvoices(invOutcome.value.invoices);
    } else {
      setInvoices([]);
      const err = invOutcome.reason;
      setInvoicesError(
        err instanceof ApiError
          ? err.message
          : "Unable to load associated invoices."
      );
    }

    setLoading(false);
  }, [activeOrgId, clientId]);

  useEffect(() => {
    setClient(null);
    setInvoices([]);
    setClientError(null);
    setInvoicesError(null);
    setNotFound(false);
    setArchiveOpen(false);
    setArchiveError(null);
    void loadData();
  }, [loadData]);

  const handleArchive = async () => {
    if (!activeOrgId || !clientId || archiving) return;
    setArchiving(true);
    setArchiveError(null);
    try {
      const updated = await api.archiveClient(activeOrgId, clientId);
      setClient(updated);
      setArchiveOpen(false);
    } catch (err) {
      if (err instanceof ApiError) {
        setArchiveError(err.message);
      } else {
        setArchiveError("Failed to archive client. Please retry.");
      }
    } finally {
      setArchiving(false);
    }
  };

  return (
    <div className="mx-auto max-w-[1320px] px-5 py-7 sm:px-8">
      <Link
        href="/clients"
        className="inline-flex items-center gap-1.5 text-[13px] font-medium text-[#626962] hover:text-[#161A17]"
      >
        <ArrowLeft className="h-3.5 w-3.5" />
        Back to Clients
      </Link>

      <div className="mt-4">
        <SessionGate
          unauthenticatedTitle="Sign in to inspect client details"
          unauthenticatedDescription="Client records require an authenticated session and an active organization."
        >
          {loading ? (
            <Card className="p-8 text-center text-[13.5px] text-[#626962]">
              Loading client details...
            </Card>
          ) : notFound ? (
            <EmptyState
              title="Client not found"
              description="This client does not exist in the selected organization, or you do not have access to it."
              action={
                <Link href="/clients">
                  <Button variant="secondary">Return to Clients</Button>
                </Link>
              }
            />
          ) : clientError || !client ? (
            <EmptyState
              icon={<AlertTriangle className="h-5 w-5 text-[#B76F0F]" />}
              title="Unable to load client"
              description={clientError || "Failed to fetch client details."}
              action={
                <Button variant="secondary" onClick={() => void loadData()}>
                  <RefreshCw className="h-4 w-4" />
                  Retry
                </Button>
              }
            />
          ) : (
            <>
              <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-end">
                <div>
                  <div className="flex items-center gap-2.5">
                    <StatusPill
                      label={client.archived_at ? "Archived" : "Active Client"}
                      tone={client.archived_at ? "neutral" : "success"}
                    />
                    <span className="font-tabular text-[12px] text-[#626962]">
                      Created {formatShortDate(client.created_at)}
                    </span>
                  </div>
                  <h1 className="font-editorial mt-2 text-[34px] font-normal leading-tight text-[#161A17]">
                    {client.name}
                  </h1>
                  <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px] text-[#434943]">
                    <span>
                      GSTIN:{" "}
                      <strong className="font-tabular font-medium">
                        {client.gstin || "Not set"}
                      </strong>
                    </span>
                    <span>
                      State code:{" "}
                      <strong className="font-tabular font-medium">
                        {client.state_code || "—"}
                      </strong>
                    </span>
                  </div>
                </div>
                <div className="flex items-center gap-2.5">
                  {!client.archived_at && (
                    <Link href={`/documents?client_id=${client.id}`}>
                      <Button variant="primary">
                        <FileStack className="h-4 w-4" />
                        Upload document
                      </Button>
                    </Link>
                  )}
                  {canWrite && !client.archived_at && (
                    <Button
                      variant="secondary"
                      onClick={() => {
                        setArchiveError(null);
                        setArchiveOpen(true);
                      }}
                    >
                      <Archive className="h-4 w-4" />
                      Archive
                    </Button>
                  )}
                </div>
              </div>

              {client.archived_at && (
                <div className="mt-4 rounded-[10px] border border-[#E7E4DC] bg-[#F5F2EA] px-4 py-3 text-[13px] text-[#434943]">
                  This client was archived on{" "}
                  <span className="font-tabular font-medium">
                    {formatShortDate(client.archived_at)}
                  </span>
                  . New document uploads and client edits are disabled while
                  existing invoices remain accessible.
                </div>
              )}

              <section className="mt-7">
                <Eyebrow>
                  Associated Invoices (
                  {invoices.length === 100 ? "100+" : invoices.length})
                </Eyebrow>
                <div className="mt-3">
                  {invoicesError ? (
                    <EmptyState
                      icon={<AlertTriangle className="h-5 w-5 text-[#B76F0F]" />}
                      title="Unable to load associated invoices"
                      description={invoicesError}
                      action={
                        <Button
                          variant="secondary"
                          onClick={() => void loadData()}
                        >
                          <RefreshCw className="h-4 w-4" />
                          Retry
                        </Button>
                      }
                    />
                  ) : invoices.length === 0 ? (
                    <EmptyState
                      icon={<FileText className="h-5 w-5" />}
                      title="No invoices for this client yet"
                      description={
                        client.archived_at
                          ? "No invoices were materialized before this client was archived."
                          : "Upload a supplier invoice document for this client to run extraction and validation."
                      }
                    />
                  ) : (
                    <Card className="overflow-hidden">
                      <div className="overflow-x-auto">
                        <table className="w-full border-collapse text-left text-[13px]">
                          <thead>
                            <tr className="border-b border-[#E7E4DC] bg-[#FBF9F5] text-[11px] font-medium uppercase tracking-[0.06em] text-[#626962]">
                              <th className="px-4 py-3">Invoice #</th>
                              <th className="px-4 py-3">Supplier</th>
                              <th className="px-4 py-3">Date</th>
                              <th className="px-4 py-3">Status</th>
                              <th className="px-4 py-3">Ver</th>
                              <th className="px-4 py-3 text-right">
                                Grand Total
                              </th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-[#E7E4DC]">
                            {invoices.map((inv) => {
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
                                  <td className="px-4 py-3 font-medium text-[#161A17]">
                                    {inv.supplier_name || "Unparsed supplier"}
                                  </td>
                                  <td className="font-tabular px-4 py-3 text-[#434943]">
                                    {formatShortDate(inv.invoice_date)}
                                  </td>
                                  <td className="px-4 py-3">
                                    <StatusPill
                                      label={pill.label}
                                      tone={pill.tone}
                                    />
                                  </td>
                                  <td className="font-tabular px-4 py-3 text-[#626962]">
                                    v{inv.version}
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
                </div>
              </section>

              <ConfirmDialog
                open={archiveOpen}
                title="Archive this client?"
                description="Archived clients cannot receive new document uploads or edits, while historical invoices and audit records remain preserved."
                confirmLabel="Archive client"
                confirmVariant="danger"
                busy={archiving}
                onCancel={() => {
                  setArchiveOpen(false);
                  setArchiveError(null);
                }}
                onConfirm={() => void handleArchive()}
              >
                {archiveError && (
                  <div
                    role="alert"
                    className="rounded-[8px] border border-[#F1C5C2] bg-[#FDF3F2] px-3 py-2 text-[12.5px] text-[#C2362F]"
                  >
                    {archiveError}
                  </div>
                )}
              </ConfirmDialog>
            </>
          )}
        </SessionGate>
      </div>
    </div>
  );
}
