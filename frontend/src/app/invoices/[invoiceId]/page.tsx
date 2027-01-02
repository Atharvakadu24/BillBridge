"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  FileSearch,
  Lock,
  Plus,
  RefreshCw,
  ShieldAlert,
  Trash2,
  ZoomIn,
  ZoomOut,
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
import type {
  InvoiceCorrectionPayload,
  InvoiceDetail,
  InvoiceLineCorrectionItem,
} from "@/lib/api/types";
import {
  decimalStringToPaise,
  formatDateTime,
  formatPaiseToInr,
  getInvoiceStatusPresentation,
  paiseToDecimalString,
} from "@/lib/format";

interface EditableHeader {
  supplier_name: string;
  supplier_gstin: string;
  buyer_name: string;
  buyer_gstin: string;
  invoice_number: string;
  invoice_date: string;
  place_of_supply: string;
  taxable_total: string;
  cgst_total: string;
  sgst_total: string;
  igst_total: string;
  cess_total: string;
  round_off: string;
  grand_total: string;
}

interface EditableLine {
  key: string;
  description: string;
  hsn_sac_code: string;
  quantity: string;
  unit: string;
  rate: string;
  taxable_value: string;
  tax_rate: string;
  cgst_amount: string;
  sgst_amount: string;
  igst_amount: string;
  cess_amount: string;
}

function toEditableHeader(inv: InvoiceDetail): EditableHeader {
  return {
    supplier_name: inv.supplier_name ?? "",
    supplier_gstin: inv.supplier_gstin ?? "",
    buyer_name: inv.buyer_name ?? "",
    buyer_gstin: inv.buyer_gstin ?? "",
    invoice_number: inv.invoice_number ?? "",
    invoice_date: inv.invoice_date ?? "",
    place_of_supply: inv.place_of_supply ?? "",
    taxable_total: paiseToDecimalString(inv.taxable_total_paise),
    cgst_total: paiseToDecimalString(inv.cgst_total_paise),
    sgst_total: paiseToDecimalString(inv.sgst_total_paise),
    igst_total: paiseToDecimalString(inv.igst_total_paise),
    cess_total: paiseToDecimalString(inv.cess_total_paise),
    round_off: paiseToDecimalString(inv.round_off_paise),
    grand_total: paiseToDecimalString(inv.grand_total_paise),
  };
}

function toEditableLines(inv: InvoiceDetail): EditableLine[] {
  return inv.lines.map((ln) => ({
    key: ln.id,
    description: ln.description ?? "",
    hsn_sac_code: ln.hsn_sac_code ?? "",
    quantity: ln.quantity ?? "",
    unit: ln.unit ?? "",
    rate: paiseToDecimalString(ln.rate_paise),
    taxable_value: paiseToDecimalString(ln.taxable_value_paise),
    tax_rate: ln.tax_rate ?? "",
    cgst_amount: paiseToDecimalString(ln.cgst_amount_paise),
    sgst_amount: paiseToDecimalString(ln.sgst_amount_paise),
    igst_amount: paiseToDecimalString(ln.igst_amount_paise),
    cess_amount: paiseToDecimalString(ln.cess_amount_paise),
  }));
}

export default function InvoiceReviewWorkspacePage() {
  const params = useParams<{ invoiceId: string }>();
  const invoiceId = params?.invoiceId;
  const { authStatus, activeOrgId, activeOrg } = useWorkspace();

  const [invoice, setInvoice] = useState<InvoiceDetail | null>(null);
  const [header, setHeader] = useState<EditableHeader | null>(null);
  const [lines, setLines] = useState<EditableLine[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedField, setSelectedField] = useState<string>("totals.grand_total");
  const [zoomPercent, setZoomPercent] = useState(100);

  const [saving, setSaving] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [conflictBanner, setConflictBanner] = useState<string | null>(null);

  const [approveOpen, setApproveOpen] = useState(false);
  const [rejectOpen, setRejectOpen] = useState(false);
  const [rejectReason, setRejectReason] = useState("");
  const [deciding, setDeciding] = useState(false);
  const requestSeq = useRef(0);

  const loadInvoice = useCallback(async () => {
    const seq = ++requestSeq.current;
    if (!activeOrgId || !invoiceId) {
      setInvoice(null);
      setHeader(null);
      setLines([]);
      setLoading(false);
      return;
    }
    setLoading(true);
    setActionError(null);
    setConflictBanner(null);
    try {
      const detail = await api.getInvoice(activeOrgId, invoiceId);
      if (seq !== requestSeq.current) return;
      setInvoice(detail);
      setHeader(toEditableHeader(detail));
      setLines(toEditableLines(detail));
    } catch {
      if (seq !== requestSeq.current) return;
      setInvoice(null);
      setHeader(null);
      setLines([]);
    } finally {
      if (seq === requestSeq.current) {
        setLoading(false);
      }
    }
  }, [activeOrgId, invoiceId]);

  useEffect(() => {
    setInvoice(null);
    setHeader(null);
    setLines([]);
    void loadInvoice();
  }, [loadInvoice]);

  const isFinalized =
    invoice?.status === "approved" || invoice?.status === "rejected";
  const canEdit =
    !isFinalized &&
    (activeOrg?.role === "owner" || activeOrg?.role === "accountant");

  const isDirty = useMemo(() => {
    if (!invoice || !header) return false;
    const origHeader = toEditableHeader(invoice);
    const origLines = toEditableLines(invoice);
    return (
      JSON.stringify(header) !== JSON.stringify(origHeader) ||
      JSON.stringify(lines) !== JSON.stringify(origLines)
    );
  }, [invoice, header, lines]);

  const activeFindings = useMemo(() => {
    const findings = invoice?.latest_revalidation_findings ?? [];
    return findings.filter((f) => f.status !== "passed");
  }, [invoice]);

  const blockingFindings = useMemo(() => {
    return activeFindings.filter(
      (f) => f.status === "failed" && f.severity === "error"
    );
  }, [activeFindings]);

  const requiresRevalidation = Boolean(
    invoice?.has_manual_corrections &&
      (invoice.revalidated_version !== invoice.version ||
        !invoice.revalidated_at)
  );

  const approvalBlocked =
    isDirty ||
    invoice?.validation_status === "invalid" ||
    blockingFindings.length > 0 ||
    requiresRevalidation;

  const handleSaveAndRevalidate = async () => {
    if (!activeOrgId || !invoice || !header) return;
    setSaving(true);
    setActionError(null);
    setConflictBanner(null);

    const lineItems: InvoiceLineCorrectionItem[] = lines.map((ln) => ({
      description: ln.description.trim() || null,
      hsn_sac_code: ln.hsn_sac_code.trim() || null,
      quantity: ln.quantity.trim() || null,
      unit: ln.unit.trim() || null,
      rate_paise: decimalStringToPaise(ln.rate),
      taxable_value_paise: decimalStringToPaise(ln.taxable_value),
      tax_rate: ln.tax_rate.trim() || null,
      cgst_amount_paise: decimalStringToPaise(ln.cgst_amount),
      sgst_amount_paise: decimalStringToPaise(ln.sgst_amount),
      igst_amount_paise: decimalStringToPaise(ln.igst_amount),
      cess_amount_paise: decimalStringToPaise(ln.cess_amount),
    }));

    const payload: InvoiceCorrectionPayload = {
      expected_version: invoice.version,
      supplier_name: header.supplier_name.trim() || null,
      supplier_gstin: header.supplier_gstin.trim() || null,
      buyer_name: header.buyer_name.trim() || null,
      buyer_gstin: header.buyer_gstin.trim() || null,
      invoice_number: header.invoice_number.trim() || null,
      invoice_date: header.invoice_date.trim() || null,
      place_of_supply: header.place_of_supply.trim() || null,
      taxable_total_paise: decimalStringToPaise(header.taxable_total),
      cgst_total_paise: decimalStringToPaise(header.cgst_total),
      sgst_total_paise: decimalStringToPaise(header.sgst_total),
      igst_total_paise: decimalStringToPaise(header.igst_total),
      cess_total_paise: decimalStringToPaise(header.cess_total),
      round_off_paise: decimalStringToPaise(header.round_off),
      grand_total_paise: decimalStringToPaise(header.grand_total),
      line_items: lineItems,
    };

    try {
      const updated = await api.correctInvoice(activeOrgId, invoice.id, payload);
      setInvoice(updated);
      setHeader(toEditableHeader(updated));
      setLines(toEditableLines(updated));
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setConflictBanner(err.message);
      } else if (err instanceof ApiError) {
        setActionError(err.message);
      } else {
        setActionError("Failed to save corrections.");
      }
    } finally {
      setSaving(false);
    }
  };

  const handleApprove = async () => {
    if (!activeOrgId || !invoice) return;
    setDeciding(true);
    setActionError(null);
    setConflictBanner(null);
    try {
      const updated = await api.approveInvoice(
        activeOrgId,
        invoice.id,
        invoice.version
      );
      setInvoice(updated);
      setHeader(toEditableHeader(updated));
      setLines(toEditableLines(updated));
      setApproveOpen(false);
    } catch (err) {
      setApproveOpen(false);
      if (err instanceof ApiError && err.status === 409) {
        setConflictBanner(err.message);
      } else if (err instanceof ApiError) {
        setActionError(err.message);
      } else {
        setActionError("Failed to approve invoice.");
      }
    } finally {
      setDeciding(false);
    }
  };

  const handleReject = async () => {
    if (!activeOrgId || !invoice || !rejectReason.trim()) return;
    setDeciding(true);
    setActionError(null);
    setConflictBanner(null);
    try {
      const updated = await api.rejectInvoice(
        activeOrgId,
        invoice.id,
        invoice.version,
        rejectReason.trim()
      );
      setInvoice(updated);
      setHeader(toEditableHeader(updated));
      setLines(toEditableLines(updated));
      setRejectOpen(false);
      setRejectReason("");
    } catch (err) {
      setRejectOpen(false);
      if (err instanceof ApiError && err.status === 409) {
        setConflictBanner(err.message);
      } else if (err instanceof ApiError) {
        setActionError(err.message);
      } else {
        setActionError("Failed to reject invoice.");
      }
    } finally {
      setDeciding(false);
    }
  };

  const addLine = () => {
    setLines((prev) => [
      ...prev,
      {
        key: `new-${Date.now()}`,
        description: "",
        hsn_sac_code: "",
        quantity: "",
        unit: "",
        rate: "",
        taxable_value: "",
        tax_rate: "",
        cgst_amount: "",
        sgst_amount: "",
        igst_amount: "",
        cess_amount: "",
      },
    ]);
  };

  const removeLine = (key: string) => {
    setLines((prev) => prev.filter((ln) => ln.key !== key));
  };

  if (authStatus !== "authenticated" || !activeOrgId) {
    return (
      <div className="mx-auto max-w-[1320px] px-5 py-7 sm:px-8">
        <SessionGate
          unauthenticatedTitle="Sign in to open the Invoice Review Workspace"
          unauthenticatedDescription="Invoice review, revalidation, and approval actions require an authenticated session and active organization."
        >
          {null}
        </SessionGate>
      </div>
    );
  }

  if (loading) {
    return (
      <div className="mx-auto max-w-[1320px] px-5 py-7 sm:px-8">
        <Card className="p-8 text-center text-[13.5px] text-[#626962]">
          Loading invoice workspace...
        </Card>
      </div>
    );
  }

  if (!invoice || !header) {
    return (
      <div className="mx-auto max-w-[1320px] px-5 py-7 sm:px-8">
        <EmptyState
          title="Invoice not found"
          description="This invoice may belong to another organization or has not been materialized yet."
          action={
            <Link href="/invoices">
              <Button variant="secondary">Return to Invoices</Button>
            </Link>
          }
        />
      </div>
    );
  }

  const statusPill = getInvoiceStatusPresentation(
    invoice.status,
    invoice.routing_outcome
  );

  const headerFields: Array<{
    key: keyof EditableHeader;
    path: string;
    label: string;
    mono?: boolean;
    type?: "text" | "date";
  }> = [
    { key: "supplier_name", path: "supplier.name", label: "Supplier Name" },
    {
      key: "supplier_gstin",
      path: "supplier.gstin",
      label: "Supplier GSTIN",
      mono: true,
    },
    { key: "buyer_name", path: "buyer.name", label: "Buyer Name" },
    {
      key: "buyer_gstin",
      path: "buyer.gstin",
      label: "Buyer GSTIN",
      mono: true,
    },
    {
      key: "invoice_number",
      path: "invoice_number",
      label: "Invoice Number",
      mono: true,
    },
    {
      key: "invoice_date",
      path: "invoice_date",
      label: "Invoice Date",
      mono: true,
      type: "date",
    },
    {
      key: "place_of_supply",
      path: "place_of_supply",
      label: "Place of Supply",
    },
  ];

  const totalFields: Array<{
    key: keyof EditableHeader;
    path: string;
    label: string;
  }> = [
    { key: "taxable_total", path: "totals.taxable", label: "Taxable Total" },
    { key: "cgst_total", path: "totals.cgst", label: "CGST" },
    { key: "sgst_total", path: "totals.sgst", label: "SGST" },
    { key: "igst_total", path: "totals.igst", label: "IGST" },
    { key: "cess_total", path: "totals.cess", label: "Cess" },
    { key: "round_off", path: "totals.round_off", label: "Round Off" },
    { key: "grand_total", path: "totals.grand_total", label: "Grand Total" },
  ];

  return (
    <div className="mx-auto max-w-[1440px] px-4 py-6 sm:px-7">
      {/* Top Action Bar */}
      <div className="flex flex-col justify-between gap-4 border-b border-[#E7E4DC] pb-5 lg:flex-row lg:items-center">
        <div>
          <Link
            href="/invoices"
            className="inline-flex items-center gap-1.5 text-[12.5px] font-medium text-[#626962] hover:text-[#161A17]"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Invoices / {invoice.invoice_number || invoice.id.slice(0, 8)}
          </Link>
          <div className="mt-1.5 flex flex-wrap items-center gap-2.5">
            <h1 className="font-editorial text-[30px] font-normal leading-tight text-[#161A17]">
              Invoice Review
            </h1>
            <StatusPill
              label={`v${invoice.version} · ${statusPill.label}`}
              tone={statusPill.tone}
            />
            <StatusPill
              label={`Routing: ${invoice.routing_outcome}`}
              tone="neutral"
            />
            {invoice.has_manual_corrections && (
              <StatusPill label="Manual edits recorded" tone="warning" />
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <Button
            variant="secondary"
            disabled={!canEdit || !isDirty || saving}
            onClick={() => void handleSaveAndRevalidate()}
          >
            {saving ? "Saving..." : "Save & Revalidate"}
          </Button>
          <Button
            variant="danger"
            disabled={!canEdit || deciding}
            onClick={() => setRejectOpen(true)}
          >
            Reject
          </Button>
          <Button
            variant="primary"
            disabled={!canEdit || approvalBlocked || deciding}
            onClick={() => setApproveOpen(true)}
            title={
              isDirty
                ? "Save & Revalidate your edits before approving"
                : invoice.validation_status === "invalid" ||
                    blockingFindings.length > 0
                  ? "Resolve blocking validation errors before approving"
                  : requiresRevalidation
                    ? "Current version requires revalidation before approving"
                    : undefined
            }
          >
            Approve Invoice
          </Button>
        </div>
      </div>

      {/* Conflict / Finalized / Error Banners */}
      {conflictBanner && (
        <div className="mt-4 flex flex-col justify-between gap-3 rounded-[10px] border border-[#F2D7AE] bg-[#FEF7EC] px-4 py-3 text-[13px] text-[#B76F0F] sm:flex-row sm:items-center">
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>
              <strong>409 Stale Version:</strong> {conflictBanner}
            </span>
          </div>
          <Button size="sm" variant="secondary" onClick={() => void loadInvoice()}>
            <RefreshCw className="h-3.5 w-3.5" />
            Reload latest version
          </Button>
        </div>
      )}

      {actionError && (
        <div className="mt-4 flex items-center gap-2 rounded-[10px] border border-[#F1C5C2] bg-[#FDF3F2] px-4 py-3 text-[13px] text-[#C2362F]">
          <ShieldAlert className="h-4 w-4 shrink-0" />
          <span>{actionError}</span>
        </div>
      )}

      {isFinalized && (
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-[10px] border border-[#E7E4DC] bg-[#F5F2EA] px-4 py-3 text-[13px] text-[#434943]">
          <div className="flex items-center gap-2">
            <Lock className="h-4 w-4 text-[#0C291E]" />
            <span>
              This invoice is <strong>{invoice.status}</strong> (finalized at{" "}
              {formatDateTime(invoice.approved_at || invoice.rejected_at)}).
              {invoice.rejection_reason
                ? ` Reason: "${invoice.rejection_reason}"`
                : ""}
            </span>
          </div>
          <StatusPill label="Immutable" tone="forest" />
        </div>
      )}

      {/* Split-Pane Review Workspace */}
      <div className="mt-5 grid gap-5 lg:grid-cols-12">
        {/* Left Pane: Forest-Green Source Document & Evidence Surface */}
        <section className="lg:col-span-5">
          <div className="sticky top-5 flex flex-col rounded-[14px] bg-[#0C291E] p-4 text-[#FBF9F5]">
            <div className="flex items-center justify-between border-b border-[#164432] pb-3">
              <div>
                <div className="text-[10.5px] font-medium uppercase tracking-[0.09em] text-[#8AA69A]">
                  Source Preview &amp; Evidence
                </div>
                <div className="font-tabular mt-0.5 text-[12px] text-[#B8CCC3]">
                  Doc {invoice.document_id.slice(0, 8)}
                </div>
              </div>
              <div className="flex items-center gap-1 rounded-[7px] border border-[#1E543E] bg-[#113527] px-2 py-1 text-[12px]">
                <button
                  type="button"
                  onClick={() => setZoomPercent((z) => Math.max(60, z - 15))}
                  className="rounded p-0.5 text-[#B8CCC3] hover:text-white"
                  aria-label="Zoom out"
                >
                  <ZoomOut className="h-3.5 w-3.5" />
                </button>
                <span className="font-tabular px-1.5 text-[11.5px]">
                  {zoomPercent}%
                </span>
                <button
                  type="button"
                  onClick={() => setZoomPercent((z) => Math.min(180, z + 15))}
                  className="rounded p-0.5 text-[#B8CCC3] hover:text-white"
                  aria-label="Zoom in"
                >
                  <ZoomIn className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>

            {/* Source Document Canvas */}
            <div
              className="mt-4 flex min-h-[380px] flex-col justify-between rounded-[10px] border border-[#1E543E] bg-[#113527] p-5"
              style={{
                transform: `scale(${zoomPercent / 100})`,
                transformOrigin: "top center",
              }}
            >
              <div className="flex items-start justify-between">
                <StatusPill label="Original file stream pending API" tone="lime" />
                <FileSearch className="h-5 w-5 text-[#8AA69A]" />
              </div>

              <div className="my-6 rounded-[10px] border border-[#C7F464]/70 bg-[#0C291E]/85 p-4 bb-evidence-ring">
                <div className="text-[10.5px] font-medium uppercase tracking-[0.08em] text-[#C7F464]">
                  Active Field Focus
                </div>
                <div className="font-tabular mt-1 text-[15px] font-medium text-[#FBF9F5]">
                  {selectedField}
                </div>
                <p className="mt-2 text-[12.5px] leading-relaxed text-[#B8CCC3]">
                  Select any header field, line item, or total on the right to
                  inspect its evidence slot. Once the backend exposes the
                  document stream and grounding artifact endpoint, the original
                  PDF/image page and OCR bounding box will render here.
                </p>
              </div>

              <div className="font-tabular space-y-1 border-t border-[#1E543E] pt-3 text-[11px] text-[#8AA69A]">
                <div>Extraction: {invoice.extraction_result_id}</div>
                <div>Grounding: {invoice.grounding_result_id}</div>
                <div>Validation: {invoice.validation_result_id}</div>
                <div>Confidence: {invoice.confidence_result_id}</div>
              </div>
            </div>
          </div>
        </section>

        {/* Right Pane: Findings, Editable Fields, Line Items, Totals & History */}
        <section className="space-y-5 lg:col-span-7">
          {/* Validation Findings */}
          <Card className="p-4">
            <div className="flex items-center justify-between">
              <Eyebrow>Deterministic Validation</Eyebrow>
              <StatusPill
                label={`Status: ${invoice.validation_status}`}
                tone={
                  blockingFindings.length > 0
                    ? "error"
                    : invoice.validation_status === "valid"
                      ? "success"
                      : "warning"
                }
              />
            </div>

            {activeFindings.length > 0 ? (
              <div className="mt-3 space-y-2">
                {activeFindings.map((finding, idx) => {
                  const isErr = finding.severity === "error";
                  return (
                    <button
                      key={`${finding.rule_code ?? "rule"}-${idx}`}
                      type="button"
                      onClick={() =>
                        finding.field_path &&
                        setSelectedField(String(finding.field_path))
                      }
                      className={`w-full rounded-[8px] border px-3.5 py-2.5 text-left text-[12.5px] bb-transition-panel ${
                        isErr
                          ? "border-[#F1C5C2] bg-[#FDF3F2] text-[#C2362F]"
                          : "border-[#F2D7AE] bg-[#FEF7EC] text-[#B76F0F]"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2 font-medium">
                        <span className="font-tabular">
                          {finding.rule_code || "VALIDATION_FINDING"}
                        </span>
                        {finding.field_path && (
                          <span className="font-tabular text-[11px] opacity-85">
                            {finding.field_path}
                          </span>
                        )}
                      </div>
                      {finding.message && (
                        <div className="mt-1 text-[#161A17]">
                          {finding.message}
                        </div>
                      )}
                    </button>
                  );
                })}
              </div>
            ) : (
              <div className="mt-2.5 flex items-center gap-2 text-[13px] text-[#434943]">
                <CheckCircle2 className="h-4 w-4 text-[#187A56]" />
                <span>
                  No revalidation findings on the current version.
                  {invoice.revalidated_at
                    ? ` Last revalidated ${formatDateTime(invoice.revalidated_at)}.`
                    : ""}
                </span>
              </div>
            )}
          </Card>

          {/* Header & GST Details */}
          <Card className="p-5">
            <Eyebrow>Header &amp; GST Details</Eyebrow>
            <div className="mt-3.5 grid gap-3.5 sm:grid-cols-2">
              {headerFields.map((field) => {
                const active = selectedField === field.path;
                return (
                  <div
                    key={field.key}
                    onClick={() => setSelectedField(field.path)}
                    className={`rounded-[9px] border p-2.5 bb-transition-panel ${
                      active
                        ? "border-[#0F5C48] bg-[#FBF9F5]"
                        : "border-[#E7E4DC] bg-white"
                    }`}
                  >
                    <label className="block text-[11px] font-medium uppercase tracking-[0.06em] text-[#626962]">
                      {field.label}
                    </label>
                    <input
                      type={field.type ?? "text"}
                      disabled={!canEdit}
                      value={header[field.key]}
                      onFocus={() => setSelectedField(field.path)}
                      onChange={(e) =>
                        setHeader((prev) =>
                          prev
                            ? { ...prev, [field.key]: e.target.value }
                            : prev
                        )
                      }
                      className={`mt-1 w-full bg-transparent text-[13.5px] text-[#161A17] focus:outline-none disabled:text-[#434943] ${
                        field.mono ? "font-tabular" : ""
                      }`}
                    />
                  </div>
                );
              })}
            </div>
          </Card>

          {/* Editable Line Items */}
          <Card className="p-5">
            <div className="flex items-center justify-between">
              <Eyebrow>Line Items ({lines.length})</Eyebrow>
              {canEdit && (
                <Button size="sm" variant="secondary" onClick={addLine}>
                  <Plus className="h-3.5 w-3.5" />
                  Add line
                </Button>
              )}
            </div>

            {lines.length === 0 ? (
              <p className="mt-3 text-[13px] text-[#626962]">
                No line items recorded on this invoice.
              </p>
            ) : (
              <div className="mt-3.5 space-y-3">
                {lines.map((ln, idx) => (
                  <div
                    key={ln.key}
                    onClick={() => setSelectedField(`line_items[${idx}]`)}
                    className={`rounded-[10px] border p-3.5 bb-transition-panel ${
                      selectedField.startsWith(`line_items[${idx}]`)
                        ? "border-[#0F5C48] bg-[#FBF9F5]"
                        : "border-[#E7E4DC] bg-white"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-tabular text-[11.5px] font-medium text-[#626962]">
                        Line {String(idx + 1).padStart(2, "0")}
                      </span>
                      {canEdit && (
                        <button
                          type="button"
                          onClick={() => removeLine(ln.key)}
                          className="rounded p-1 text-[#626962] hover:bg-[#FDF3F2] hover:text-[#C2362F]"
                          aria-label={`Remove line ${idx + 1}`}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>

                    <div className="mt-2 grid gap-2.5 sm:grid-cols-6">
                      <div className="sm:col-span-4">
                        <label className="block text-[10.5px] text-[#626962]">
                          Description
                        </label>
                        <input
                          type="text"
                          disabled={!canEdit}
                          value={ln.description}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((item) =>
                                item.key === ln.key
                                  ? { ...item, description: e.target.value }
                                  : item
                              )
                            )
                          }
                          className="mt-0.5 w-full rounded-[6px] border border-[#E7E4DC] bg-[#FBF9F5] px-2.5 py-1.5 text-[13px] focus:border-[#0F5C48] focus:bg-white focus:outline-none disabled:bg-transparent"
                        />
                      </div>
                      <div className="sm:col-span-2">
                        <label className="block text-[10.5px] text-[#626962]">
                          HSN / SAC
                        </label>
                        <input
                          type="text"
                          disabled={!canEdit}
                          value={ln.hsn_sac_code}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((item) =>
                                item.key === ln.key
                                  ? { ...item, hsn_sac_code: e.target.value }
                                  : item
                              )
                            )
                          }
                          className="font-tabular mt-0.5 w-full rounded-[6px] border border-[#E7E4DC] bg-[#FBF9F5] px-2.5 py-1.5 text-[12.5px] focus:border-[#0F5C48] focus:bg-white focus:outline-none disabled:bg-transparent"
                        />
                      </div>

                      <div>
                        <label className="block text-[10.5px] text-[#626962]">
                          Qty
                        </label>
                        <input
                          type="text"
                          disabled={!canEdit}
                          value={ln.quantity}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((item) =>
                                item.key === ln.key
                                  ? { ...item, quantity: e.target.value }
                                  : item
                              )
                            )
                          }
                          className="font-tabular mt-0.5 w-full rounded-[6px] border border-[#E7E4DC] bg-[#FBF9F5] px-2 py-1.5 text-[12.5px] focus:border-[#0F5C48] focus:bg-white focus:outline-none disabled:bg-transparent"
                        />
                      </div>
                      <div>
                        <label className="block text-[10.5px] text-[#626962]">
                          Rate (₹)
                        </label>
                        <input
                          type="text"
                          disabled={!canEdit}
                          value={ln.rate}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((item) =>
                                item.key === ln.key
                                  ? { ...item, rate: e.target.value }
                                  : item
                              )
                            )
                          }
                          className="font-tabular mt-0.5 w-full rounded-[6px] border border-[#E7E4DC] bg-[#FBF9F5] px-2 py-1.5 text-[12.5px] focus:border-[#0F5C48] focus:bg-white focus:outline-none disabled:bg-transparent"
                        />
                      </div>
                      <div>
                        <label className="block text-[10.5px] text-[#626962]">
                          Taxable (₹)
                        </label>
                        <input
                          type="text"
                          disabled={!canEdit}
                          value={ln.taxable_value}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((item) =>
                                item.key === ln.key
                                  ? { ...item, taxable_value: e.target.value }
                                  : item
                              )
                            )
                          }
                          className="font-tabular mt-0.5 w-full rounded-[6px] border border-[#E7E4DC] bg-[#FBF9F5] px-2 py-1.5 text-[12.5px] focus:border-[#0F5C48] focus:bg-white focus:outline-none disabled:bg-transparent"
                        />
                      </div>
                      <div>
                        <label className="block text-[10.5px] text-[#626962]">
                          CGST (₹)
                        </label>
                        <input
                          type="text"
                          disabled={!canEdit}
                          value={ln.cgst_amount}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((item) =>
                                item.key === ln.key
                                  ? { ...item, cgst_amount: e.target.value }
                                  : item
                              )
                            )
                          }
                          className="font-tabular mt-0.5 w-full rounded-[6px] border border-[#E7E4DC] bg-[#FBF9F5] px-2 py-1.5 text-[12.5px] focus:border-[#0F5C48] focus:bg-white focus:outline-none disabled:bg-transparent"
                        />
                      </div>
                      <div>
                        <label className="block text-[10.5px] text-[#626962]">
                          SGST (₹)
                        </label>
                        <input
                          type="text"
                          disabled={!canEdit}
                          value={ln.sgst_amount}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((item) =>
                                item.key === ln.key
                                  ? { ...item, sgst_amount: e.target.value }
                                  : item
                              )
                            )
                          }
                          className="font-tabular mt-0.5 w-full rounded-[6px] border border-[#E7E4DC] bg-[#FBF9F5] px-2 py-1.5 text-[12.5px] focus:border-[#0F5C48] focus:bg-white focus:outline-none disabled:bg-transparent"
                        />
                      </div>
                      <div>
                        <label className="block text-[10.5px] text-[#626962]">
                          IGST (₹)
                        </label>
                        <input
                          type="text"
                          disabled={!canEdit}
                          value={ln.igst_amount}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((item) =>
                                item.key === ln.key
                                  ? { ...item, igst_amount: e.target.value }
                                  : item
                              )
                            )
                          }
                          className="font-tabular mt-0.5 w-full rounded-[6px] border border-[#E7E4DC] bg-[#FBF9F5] px-2 py-1.5 text-[12.5px] focus:border-[#0F5C48] focus:bg-white focus:outline-none disabled:bg-transparent"
                        />
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </Card>

          {/* Totals & Reconciliation */}
          <Card className="p-5">
            <div className="flex items-center justify-between">
              <Eyebrow>Totals &amp; Reconciliation (Integer Paise Persisted)</Eyebrow>
              <span className="font-tabular text-[12.5px] font-medium text-[#0F5C48]">
                Persisted:{" "}
                {formatPaiseToInr(
                  invoice.grand_total_paise,
                  invoice.currency ?? "INR"
                )}
              </span>
            </div>

            <div className="mt-3.5 grid grid-cols-2 gap-3 sm:grid-cols-4">
              {totalFields.map((tf) => {
                const active = selectedField === tf.path;
                const isGrand = tf.key === "grand_total";
                return (
                  <div
                    key={tf.key}
                    onClick={() => setSelectedField(tf.path)}
                    className={`rounded-[9px] border p-2.5 bb-transition-panel ${
                      isGrand ? "sm:col-span-2" : ""
                    } ${
                      active
                        ? "border-[#0F5C48] bg-[#FBF9F5]"
                        : "border-[#E7E4DC] bg-white"
                    }`}
                  >
                    <label className="block text-[10.5px] font-medium uppercase tracking-[0.06em] text-[#626962]">
                      {tf.label} (₹)
                    </label>
                    <input
                      type="text"
                      disabled={!canEdit}
                      value={header[tf.key]}
                      onFocus={() => setSelectedField(tf.path)}
                      onChange={(e) =>
                        setHeader((prev) =>
                          prev ? { ...prev, [tf.key]: e.target.value } : prev
                        )
                      }
                      className={`font-tabular mt-1 w-full bg-transparent text-[#161A17] focus:outline-none disabled:text-[#434943] ${
                        isGrand ? "text-[16px] font-semibold" : "text-[13.5px]"
                      }`}
                    />
                  </div>
                );
              })}
            </div>
          </Card>

          {/* Append-only Audit History */}
          <Card className="p-5">
            <Eyebrow>Audit Trail</Eyebrow>
            <div className="mt-3 space-y-2.5 text-[12.5px]">
              {invoice.decision_history.map((d) => (
                <div
                  key={d.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-[#E7E4DC] bg-[#FBF9F5] px-3 py-2"
                >
                  <div>
                    <StatusPill
                      label={d.decision.toUpperCase()}
                      tone={d.decision === "approved" ? "success" : "error"}
                    />
                    <span className="ml-2 text-[#161A17]">
                      v{d.previous_version} → v{d.new_version}
                      {d.reason ? ` · "${d.reason}"` : ""}
                    </span>
                  </div>
                  <span className="font-tabular text-[11.5px] text-[#626962]">
                    {formatDateTime(d.created_at)}
                  </span>
                </div>
              ))}
              {invoice.correction_history.map((c) => (
                <div
                  key={c.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-[#E7E4DC] bg-white px-3 py-2"
                >
                  <div>
                    <span className="font-medium text-[#161A17]">
                      Correction v{c.previous_version} → v{c.new_version}
                    </span>
                    <span className="ml-2 text-[#626962]">
                      ({c.field_changes.length} header, {c.line_changes.length}{" "}
                      line changes · {c.revalidation_status})
                    </span>
                  </div>
                  <span className="font-tabular text-[11.5px] text-[#626962]">
                    {formatDateTime(c.created_at)}
                  </span>
                </div>
              ))}
              {invoice.decision_history.length === 0 &&
                invoice.correction_history.length === 0 && (
                  <p className="text-[#626962]">
                    No manual corrections or final decisions recorded yet.
                  </p>
                )}
            </div>
          </Card>
        </section>
      </div>

      {/* Approve Confirmation Dialog */}
      <ConfirmDialog
        open={approveOpen}
        title="Approve this invoice?"
        description={`Confirm explicit accountant approval for ${
          invoice.invoice_number || invoice.id.slice(0, 8)
        } (v${invoice.version}). Approved invoices are locked against further edits.`}
        confirmLabel="Approve Invoice"
        confirmVariant="primary"
        busy={deciding}
        onCancel={() => setApproveOpen(false)}
        onConfirm={() => void handleApprove()}
      />

      {/* Reject Confirmation Dialog */}
      <ConfirmDialog
        open={rejectOpen}
        title="Reject this invoice?"
        description="Provide a non-blank audit reason. Rejected invoices are finalized and locked."
        confirmLabel="Reject Invoice"
        confirmVariant="danger"
        busy={deciding || !rejectReason.trim()}
        onCancel={() => {
          setRejectOpen(false);
          setRejectReason("");
        }}
        onConfirm={() => void handleReject()}
      >
        <textarea
          rows={3}
          required
          value={rejectReason}
          onChange={(e) => setRejectReason(e.target.value)}
          placeholder="e.g., Duplicate supplier invoice or invalid GSTIN mismatch..."
          className="w-full rounded-[8px] border border-[#E7E4DC] bg-[#FBF9F5] p-2.5 text-[13px] focus:border-[#0F5C48] focus:bg-white focus:outline-none"
        />
      </ConfirmDialog>
    </div>
  );
}
