"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { ArrowLeft, Archive, FileStack, FileText } from "lucide-react";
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
import { api } from "@/lib/api/client";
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
  const [invoices, setInvoices] = useState<InvoiceSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [archiving, setArchiving] = useState(false);
  const requestSeq = useRef(0);

  const canWrite =
    activeOrg?.role === "owner" || activeOrg?.role === "accountant";

  const loadData = useCallback(async () => {
    const seq = ++requestSeq.current;
    if (!activeOrgId || !clientId) {
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const [cli, invs] = await Promise.all([
        api.getClient(activeOrgId, clientId),
        api.listInvoices(activeOrgId, { clientId, limit: 50 }),
      ]);
      if (seq !== requestSeq.current) return;
      setClient(cli);
      setInvoices(invs.invoices);
    } catch {
      if (seq !== requestSeq.current) return;
      setClient(null);
      setInvoices([]);
    } finally {
      if (seq === requestSeq.current) {
        setLoading(false);
      }
    }
  }, [activeOrgId, clientId]);

  useEffect(() => {
    setClient(null);
    setInvoices([]);
    void loadData();
  }, [loadData]);

  const handleArchive = async () => {
    if (!activeOrgId || !clientId) return;
    setArchiving(true);
    try {
      const updated = await api.archiveClient(activeOrgId, clientId);
      setClient(updated);
      setArchiveOpen(false);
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

      <SessionGate
        unauthenticatedTitle="Sign in to inspect client details"
        unauthenticatedDescription="Client records require an authenticated session and an active organization."
      >
      {loading ? (
        <Card className="mt-5 p-8 text-center text-[13.5px] text-[#626962]">
          Loading client details...
        </Card>
      ) : !client ? (
        <div className="mt-5">
          <EmptyState
            title="Client not found"
            description="Sign in with an organization that owns this client, or return to the directory."
          />
        </div>
      ) : (
        <>
          <div className="mt-4 flex flex-col justify-between gap-4 sm:flex-row sm:items-end">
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
                <Button variant="secondary" onClick={() => setArchiveOpen(true)}>
                  <Archive className="h-4 w-4" />
                  Archive
                </Button>
              )}
            </div>
          </div>

          <section className="mt-7">
            <Eyebrow>Associated Invoices ({invoices.length})</Eyebrow>
            <div className="mt-3">
              {invoices.length === 0 ? (
                <EmptyState
                  icon={<FileText className="h-5 w-5" />}
                  title="No invoices for this client yet"
                  description="Upload a supplier invoice document for this client to run extraction and validation."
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
                          <th className="px-4 py-3 text-right">Grand Total</th>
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
                                <StatusPill label={pill.label} tone={pill.tone} />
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
            onCancel={() => setArchiveOpen(false)}
            onConfirm={() => void handleArchive()}
          />
        </>
      )}
      </SessionGate>
    </div>
  );
}
