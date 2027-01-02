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
} from "lucide-react";
import { SessionGate } from "@/components/auth/SessionGate";
import { DocumentEvidenceViewer } from "@/components/invoices/DocumentEvidenceViewer";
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
  FieldGroundingResult,
  InvoiceCorrectionPayload,
  InvoiceDetail,
  InvoiceGroundingResponse,
  InvoiceLineCorrectionItem,
} from "@/lib/api/types";
import {
  formatDateTime,
  formatPaiseToInr,
  getInvoiceStatusPresentation,
  normalizeDecimalInput,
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
  const [invoiceError, setInvoiceError] = useState<string | null>(null);
  const [notFound, setNotFound] = useState(false);

  const [grounding, setGrounding] = useState<InvoiceGroundingResponse | null>(
    null
  );
  const [groundingError, setGroundingError] = useState<string | null>(null);

  const [header, setHeader] = useState<EditableHeader | null>(null);
  const [lines, setLines] = useState<EditableLine[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedField, setSelectedField] = useState<string>(
    "totals.grand_total"
  );
  const [mobilePane, setMobilePane] = useState<"review" | "document">("review");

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
      setGrounding(null);
      setHeader(null);
      setLines([]);
      setInvoiceError(null);
      setGroundingError(null);
      setNotFound(false);
      setLoading(false);
      return;
    }

    setLoading(true);
    setActionError(null);
    setConflictBanner(null);
    setInvoiceError(null);
    setGroundingError(null);
    setNotFound(false);

    const [invOutcome, groundOutcome] = await Promise.allSettled([
      api.getInvoice(activeOrgId, invoiceId),
      api.getInvoiceGrounding(activeOrgId, invoiceId),
    ]);

    if (seq !== requestSeq.current) return;

    if (invOutcome.status === "fulfilled") {
      const detail = invOutcome.value;
      setInvoice(detail);
      setHeader(toEditableHeader(detail));
      setLines(toEditableLines(detail));
    } else {
      setInvoice(null);
      setHeader(null);
      setLines([]);
      const err = invOutcome.reason;
      if (err instanceof ApiError && err.status === 404) {
        setNotFound(true);
      } else {
        setInvoiceError(
          err instanceof ApiError ? err.message : "Unable to load invoice."
        );
      }
    }

    if (groundOutcome.status === "fulfilled") {
      setGrounding(groundOutcome.value);
    } else {
      setGrounding(null);
      const err = groundOutcome.reason;
      setGroundingError(
        err instanceof ApiError
          ? err.message
          : "Grounding evidence could not be loaded."
      );
    }

    setLoading(false);
  }, [activeOrgId, invoiceId]);

  useEffect(() => {
    setInvoice(null);
    setGrounding(null);
    setHeader(null);
    setLines([]);
    void loadInvoice();
  }, [loadInvoice]);

  const isFinalized =
    invoice?.status === "approved" || invoice?.status === "rejected";
  const canEdit =
    !isFinalized &&
    (activeOrg?.role === "owner" || activeOrg?.role === "accountant");

  const origHeader = useMemo(
    () => (invoice ? toEditableHeader(invoice) : null),
    [invoice]
  );
  const origLines = useMemo(
    () => (invoice ? toEditableLines(invoice) : []),
    [invoice]
  );

  const isDirty = useMemo(() => {
    if (!origHeader || !header) return false;
    return (
      JSON.stringify(header) !== JSON.stringify(origHeader) ||
      JSON.stringify(lines) !== JSON.stringify(origLines)
    );
  }, [origHeader, origLines, header, lines]);

  // Track fields edited locally or in prior saved corrections so they never appear AI-grounded
  const manuallyCorrectedPaths = useMemo(() => {
    const set = new Set<string>();
    if (invoice) {
      for (const corr of invoice.correction_history) {
        for (const fc of corr.field_changes) {
          if (typeof fc.field_path === "string") {
            set.add(fc.field_path);
          }
        }
        if (corr.line_changes.length > 0) {
          set.add("line_items");
        }
      }
    }
    if (origHeader && header) {
      const map: Array<[keyof EditableHeader, string]> = [
        ["supplier_name", "header.supplier_name"],
        ["supplier_gstin", "header.supplier_gstin"],
        ["buyer_name", "header.buyer_name"],
        ["buyer_gstin", "header.buyer_gstin"],
        ["invoice_number", "header.invoice_number"],
        ["invoice_date", "header.invoice_date"],
        ["place_of_supply", "header.place_of_supply"],
        ["taxable_total", "totals.taxable_total"],
        ["cgst_total", "totals.cgst_total"],
        ["sgst_total", "totals.sgst_total"],
        ["igst_total", "totals.igst_total"],
        ["cess_total", "totals.cess_total"],
        ["round_off", "totals.round_off"],
        ["grand_total", "totals.grand_total"],
      ];
      for (const [key, path] of map) {
        if (header[key] !== origHeader[key]) {
          set.add(path);
        }
      }
    }
    if (JSON.stringify(lines) !== JSON.stringify(origLines)) {
      set.add("line_items");
    }
    return set;
  }, [invoice, origHeader, header, lines, origLines]);

  const groundingByPath = useMemo(() => {
    const map = new Map<string, FieldGroundingResult>();
    if (grounding) {
      for (const field of grounding.fields) {
        map.set(field.field_path, field);
      }
    }
    return map;
  }, [grounding]);

  const activeGroundingField = useMemo(() => {
    if (!grounding) return null;
    const direct = groundingByPath.get(selectedField);
    if (direct) return direct;
    if (selectedField.startsWith("line_items[")) {
      return (
        grounding.fields.find((f) => f.field_path.startsWith(selectedField)) ??
        null
      );
    }
    return null;
  }, [grounding, groundingByPath, selectedField]);

  const isSelectedFieldManuallyEdited =
    manuallyCorrectedPaths.has(selectedField) ||
    (selectedField.startsWith("line_items[") &&
      manuallyCorrectedPaths.has("line_items"));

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
    if (!activeOrgId || !invoice || !header || saving) return;
    setActionError(null);
    setConflictBanner(null);

    const decimalFields: Array<[string, string]> = [
      ["Taxable Total", header.taxable_total],
      ["CGST", header.cgst_total],
      ["SGST", header.sgst_total],
      ["IGST", header.igst_total],
      ["Cess", header.cess_total],
      ["Round Off", header.round_off],
      ["Grand Total", header.grand_total],
    ];
    for (const [label, raw] of decimalFields) {
      if (raw.trim() && normalizeDecimalInput(raw) === null) {
        setActionError(`${label} must be a valid decimal amount (up to 4 decimals).`);
        return;
      }
    }

    const lineItems: InvoiceLineCorrectionItem[] = [];
    for (let i = 0; i < lines.length; i += 1) {
      const ln = lines[i];
      const lineDecimals: Array<[string, string]> = [
        ["Quantity", ln.quantity],
        ["Rate", ln.rate],
        ["Taxable value", ln.taxable_value],
        ["Tax rate", ln.tax_rate],
        ["CGST", ln.cgst_amount],
        ["SGST", ln.sgst_amount],
        ["IGST", ln.igst_amount],
        ["Cess", ln.cess_amount],
      ];
      for (const [label, raw] of lineDecimals) {
        if (raw.trim() && normalizeDecimalInput(raw) === null) {
          setActionError(
            `Line ${i + 1} ${label} must be a valid decimal number.`
          );
          return;
        }
      }
      lineItems.push({
        description: ln.description.trim() || null,
        hsn_sac_code: ln.hsn_sac_code.trim() || null,
        quantity: normalizeDecimalInput(ln.quantity),
        unit: ln.unit.trim() || null,
        rate: normalizeDecimalInput(ln.rate),
        taxable_value: normalizeDecimalInput(ln.taxable_value),
        tax_rate: normalizeDecimalInput(ln.tax_rate),
        cgst_amount: normalizeDecimalInput(ln.cgst_amount),
        sgst_amount: normalizeDecimalInput(ln.sgst_amount),
        igst_amount: normalizeDecimalInput(ln.igst_amount),
        cess_amount: normalizeDecimalInput(ln.cess_amount),
      });
    }

    const payload: InvoiceCorrectionPayload = {
      expected_version: invoice.version,
      supplier_name: header.supplier_name.trim() || null,
      supplier_gstin: header.supplier_gstin.trim().toUpperCase() || null,
      buyer_name: header.buyer_name.trim() || null,
      buyer_gstin: header.buyer_gstin.trim().toUpperCase() || null,
      invoice_number: header.invoice_number.trim() || null,
      invoice_date: header.invoice_date.trim() || null,
      place_of_supply: header.place_of_supply.trim() || null,
      taxable_total: normalizeDecimalInput(header.taxable_total),
      cgst_total: normalizeDecimalInput(header.cgst_total),
      sgst_total: normalizeDecimalInput(header.sgst_total),
      igst_total: normalizeDecimalInput(header.igst_total),
      cess_total: normalizeDecimalInput(header.cess_total),
      round_off: normalizeDecimalInput(header.round_off),
      grand_total: normalizeDecimalInput(header.grand_total),
      line_items: lineItems,
    };

    setSaving(true);
    try {
      const updated = await api.correctInvoice(
        activeOrgId,
        invoice.id,
        payload
      );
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
    if (!activeOrgId || !invoice || deciding) return;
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
    if (!activeOrgId || !invoice || !rejectReason.trim() || deciding) return;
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

  if (notFound) {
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

  if (invoiceError || !invoice || !header) {
    return (
      <div className="mx-auto max-w-[1320px] px-5 py-7 sm:px-8">
        <EmptyState
          icon={<AlertTriangle className="h-5 w-5 text-[#B76F0F]" />}
          title="Unable to load invoice"
          description={invoiceError || "Failed to retrieve invoice details."}
          action={
            <Button variant="secondary" onClick={() => void loadInvoice()}>
              <RefreshCw className="h-4 w-4" />
              Retry
            </Button>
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
    {
      key: "supplier_name",
      path: "header.supplier_name",
      label: "Supplier Name",
    },
    {
      key: "supplier_gstin",
      path: "header.supplier_gstin",
      label: "Supplier GSTIN",
      mono: true,
    },
    { key: "buyer_name", path: "header.buyer_name", label: "Buyer Name" },
    {
      key: "buyer_gstin",
      path: "header.buyer_gstin",
      label: "Buyer GSTIN",
      mono: true,
    },
    {
      key: "invoice_number",
      path: "header.invoice_number",
      label: "Invoice Number",
      mono: true,
    },
    {
      key: "invoice_date",
      path: "header.invoice_date",
      label: "Invoice Date",
      mono: true,
      type: "date",
    },
    {
      key: "place_of_supply",
      path: "header.place_of_supply",
      label: "Place of Supply",
    },
  ];

  const totalFields: Array<{
    key: keyof EditableHeader;
    path: string;
    label: string;
  }> = [
    { key: "taxable_total", path: "totals.taxable_total", label: "Taxable Total" },
    { key: "cgst_total", path: "totals.cgst_total", label: "CGST" },
    { key: "sgst_total", path: "totals.sgst_total", label: "SGST" },
    { key: "igst_total", path: "totals.igst_total", label: "IGST" },
    { key: "cess_total", path: "totals.cess_total", label: "Cess" },
    { key: "round_off", path: "totals.round_off", label: "Round Off" },
    { key: "grand_total", path: "totals.grand_total", label: "Grand Total" },
  ];

  const renderGroundingBadge = (path: string) => {
    if (manuallyCorrectedPaths.has(path)) {
      return (
        <span className="text-[10.5px] font-medium text-[#B76F0F]">
          Manual edit
        </span>
      );
    }
    const g = groundingByPath.get(path);
    if (!g) return null;
    if (g.status === "grounded") {
      return (
        <span className="text-[10.5px] font-medium text-[#187A56]">
          Grounded
        </span>
      );
    }
    if (g.status === "ambiguous") {
      return (
        <span className="text-[10.5px] font-medium text-[#B76F0F]">
          Ambiguous
        </span>
      );
    }
    return (
      <span className="text-[10.5px] font-medium text-[#C2362F]">
        {g.status === "ungrounded" ? "Ungrounded" : "Missing"}
      </span>
    );
  };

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
            onClick={() => {
              setRejectReason("");
              setRejectOpen(true);
            }}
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

      {/* Conflict / Error / Finalized Banners */}
      {conflictBanner && (
        <div
          role="alert"
          className="mt-4 flex flex-col justify-between gap-3 rounded-[10px] border border-[#F2D7AE] bg-[#FEF7EC] px-4 py-3 text-[13px] text-[#B76F0F] sm:flex-row sm:items-center"
        >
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
        <div
          role="alert"
          className="mt-4 flex items-center gap-2 rounded-[10px] border border-[#F1C5C2] bg-[#FDF3F2] px-4 py-3 text-[13px] text-[#C2362F]"
        >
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

      {/* Mobile Pane Switcher */}
      <div className="mt-4 grid grid-cols-2 gap-1 rounded-[10px] border border-[#E7E4DC] bg-white p-1 lg:hidden">
        <button
          type="button"
          onClick={() => setMobilePane("review")}
          className={`rounded-[7px] py-2 text-[13px] font-medium bb-transition-panel ${
            mobilePane === "review"
              ? "bg-[#0C291E] text-[#FBF9F5]"
              : "text-[#434943]"
          }`}
        >
          Extracted Review
        </button>
        <button
          type="button"
          onClick={() => setMobilePane("document")}
          className={`inline-flex items-center justify-center gap-1.5 rounded-[7px] py-2 text-[13px] font-medium bb-transition-panel ${
            mobilePane === "document"
              ? "bg-[#0C291E] text-[#FBF9F5]"
              : "text-[#434943]"
          }`}
        >
          <FileSearch className="h-3.5 w-3.5" />
          Original Document
        </button>
      </div>

      {/* Split-Pane Review Workspace */}
      <div className="mt-5 grid gap-5 lg:grid-cols-12">
        {/* Left Pane: Authenticated Document Preview & Evidence */}
        <section
          className={`lg:col-span-5 ${
            mobilePane === "document" ? "block" : "hidden lg:block"
          }`}
        >
          <div className="lg:sticky lg:top-5">
            <DocumentEvidenceViewer
              orgId={activeOrgId}
              documentId={invoice.document_id}
              activeField={activeGroundingField}
              selectedFieldPath={selectedField}
              isManuallyEdited={isSelectedFieldManuallyEdited}
              groundingError={groundingError}
              extractionResultId={invoice.extraction_result_id}
              groundingResultId={invoice.grounding_result_id}
            />
          </div>
        </section>

        {/* Right Pane: Findings, Editable Fields, Line Items, Totals & History */}
        <section
          className={`space-y-5 lg:col-span-7 ${
            mobilePane === "review" ? "block" : "hidden lg:block"
          }`}
        >
          {/* Validation & Confidence Summary */}
          <Card className="p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Eyebrow>Deterministic Validation &amp; Grounding</Eyebrow>
              <div className="flex flex-wrap items-center gap-2">
                {grounding && (
                  <span className="font-tabular text-[11.5px] text-[#626962]">
                    {grounding.summary.grounded_count}/
                    {grounding.summary.total_fields} grounded ·{" "}
                    {grounding.summary.ambiguous_count} ambiguous ·{" "}
                    {grounding.summary.ungrounded_count} ungrounded
                  </span>
                )}
                <StatusPill
                  label={`Status: ${invoice.validation_status}`}
                  tone={
                    blockingFindings.length > 0 ||
                    invoice.validation_status === "invalid"
                      ? "error"
                      : invoice.validation_status === "valid"
                        ? "success"
                        : "warning"
                  }
                />
              </div>
            </div>
            <p className="mt-1.5 text-[11.5px] text-[#626962]">
              Routing ({invoice.routing_outcome}) uses deterministic heuristic
              scoring, not calibrated probabilities. Human approval is always
              required.
            </p>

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
                  No active validation findings on v{invoice.version}.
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
                    <div className="flex items-center justify-between gap-2">
                      <label className="block text-[11px] font-medium uppercase tracking-[0.06em] text-[#626962]">
                        {field.label}
                      </label>
                      {renderGroundingBadge(field.path)}
                    </div>
                    <input
                      type={field.type ?? "text"}
                      disabled={!canEdit}
                      value={header[field.key]}
                      placeholder="Missing"
                      onFocus={() => setSelectedField(field.path)}
                      onChange={(e) =>
                        setHeader((prev) =>
                          prev
                            ? { ...prev, [field.key]: e.target.value }
                            : prev
                        )
                      }
                      className={`mt-1 w-full bg-transparent text-[13.5px] text-[#161A17] placeholder:text-[#A5ABA3] focus:outline-none disabled:text-[#434943] ${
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
                          onFocus={() =>
                            setSelectedField(`line_items[${idx}].description`)
                          }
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
                          onFocus={() =>
                            setSelectedField(`line_items[${idx}].hsn_sac_code`)
                          }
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
                          Unit
                        </label>
                        <input
                          type="text"
                          disabled={!canEdit}
                          value={ln.unit}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((item) =>
                                item.key === ln.key
                                  ? { ...item, unit: e.target.value }
                                  : item
                              )
                            )
                          }
                          className="mt-0.5 w-full rounded-[6px] border border-[#E7E4DC] bg-[#FBF9F5] px-2 py-1.5 text-[12.5px] focus:border-[#0F5C48] focus:bg-white focus:outline-none disabled:bg-transparent"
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
                          Tax %
                        </label>
                        <input
                          type="text"
                          disabled={!canEdit}
                          value={ln.tax_rate}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((item) =>
                                item.key === ln.key
                                  ? { ...item, tax_rate: e.target.value }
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
                      <div>
                        <label className="block text-[10.5px] text-[#626962]">
                          Cess (₹)
                        </label>
                        <input
                          type="text"
                          disabled={!canEdit}
                          value={ln.cess_amount}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((item) =>
                                item.key === ln.key
                                  ? { ...item, cess_amount: e.target.value }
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
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Eyebrow>
                Totals &amp; Reconciliation (Integer Paise Persisted)
              </Eyebrow>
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
                    <div className="flex items-center justify-between gap-1">
                      <label className="block text-[10.5px] font-medium uppercase tracking-[0.06em] text-[#626962]">
                        {tf.label} (₹)
                      </label>
                      {renderGroundingBadge(tf.path)}
                    </div>
                    <input
                      type="text"
                      disabled={!canEdit}
                      value={header[tf.key]}
                      placeholder="0.00"
                      onFocus={() => setSelectedField(tf.path)}
                      onChange={(e) =>
                        setHeader((prev) =>
                          prev ? { ...prev, [tf.key]: e.target.value } : prev
                        )
                      }
                      className={`font-tabular mt-1 w-full bg-transparent text-[#161A17] placeholder:text-[#A5ABA3] focus:outline-none disabled:text-[#434943] ${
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
        description="Provide a non-blank audit reason (at least 3 characters). Rejected invoices are finalized and locked."
        confirmLabel="Reject Invoice"
        confirmVariant="danger"
        busy={deciding || rejectReason.trim().length < 3}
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
