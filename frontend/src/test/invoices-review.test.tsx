import React from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import InvoicesPage from "@/app/invoices/page";
import InvoiceReviewWorkspacePage from "@/app/invoices/[invoiceId]/page";
import {
  bboxToPercentStyle,
  DocumentEvidenceViewer,
} from "@/components/invoices/DocumentEvidenceViewer";
import { WorkspaceProvider } from "@/components/providers/WorkspaceProvider";

let mockInvoiceId = "inv-1";

vi.mock("next/navigation", () => ({
  useParams: () => ({ invoiceId: mockInvoiceId }),
}));

vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...props
  }: {
    href: string;
    children: React.ReactNode;
  }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function makeInvoiceDetail(overrides: Record<string, unknown> = {}) {
  return {
    id: "inv-1",
    org_id: "org-1",
    client_id: "cli-1",
    document_id: "doc-1",
    extraction_result_id: "ext-11111111",
    grounding_result_id: "grd-11111111",
    validation_result_id: "val-11111111",
    confidence_result_id: "cnf-11111111",
    status: "needs_review",
    version: 1,
    routing_outcome: "manual_review_required",
    validation_status: "valid_with_warnings",
    has_manual_corrections: false,
    revalidated_at: null,
    revalidated_version: null,
    approved_by: null,
    approved_at: null,
    rejected_by: null,
    rejected_at: null,
    rejection_reason: null,
    supplier_name: "Kaveri Office Supplies",
    supplier_gstin: "29AAACK1234F1Z5",
    buyer_name: "Meridian Retail",
    buyer_gstin: "29AAACM1122K1Z5",
    invoice_number: "INV-2027-0842",
    invoice_date: "2027-01-01",
    place_of_supply: "29-Karnataka",
    taxable_total_paise: 3850000,
    cgst_total_paise: 346500,
    sgst_total_paise: 346500,
    igst_total_paise: 0,
    cess_total_paise: 0,
    round_off_paise: 0,
    grand_total_paise: 4543000,
    currency: "INR",
    latest_revalidation_findings: [],
    created_at: "2027-01-01T00:00:00Z",
    updated_at: "2027-01-01T00:00:00Z",
    lines: [],
    correction_history: [],
    decision_history: [],
    ...overrides,
  };
}

describe("Phase 5.5 — Invoice Management & Review Workspace", () => {
  beforeEach(() => {
    mockInvoiceId = "inv-1";
    window.localStorage.clear();
    document.cookie =
      "billbridge_csrf=csrf-55; expires=Thu, 01 Jan 2099 00:00:00 GMT; path=/";
  });

  it("maps normalized [0,1] top-left bounding boxes accurately", () => {
    expect(
      bboxToPercentStyle({ x0: 0.68, y0: 0.78, x1: 0.92, y1: 0.83 })
    ).toEqual({
      left: "68.0000%",
      top: "78.0000%",
      width: "24.0000%",
      height: "5.0000%",
    });
  });

  it("paginates and filters /invoices", async () => {
    const page1 = Array.from({ length: 25 }, (_, i) => ({
      id: `inv-${i + 1}`,
      org_id: "org-1",
      client_id: "cli-1",
      document_id: `doc-${i + 1}`,
      status: "needs_review",
      version: 1,
      routing_outcome: "manual_review_required",
      validation_status: "valid",
      has_manual_corrections: false,
      supplier_name: `Supplier ${i + 1}`,
      supplier_gstin: "29AAACK1234F1Z5",
      invoice_number: `INV-${i + 1}`,
      invoice_date: "2027-01-01",
      grand_total_paise: 10000,
      currency: "INR",
      created_at: "2027-01-01T00:00:00Z",
      updated_at: "2027-01-01T00:00:00Z",
    }));

    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/v1/organizations") {
        return Promise.resolve(
          jsonResponse({
            organizations: [
              {
                organization_id: "org-1",
                organization_name: "Org One",
                role: "viewer",
              },
            ],
          })
        );
      }
      if (url.startsWith("/api/v1/invoices?limit=25&offset=25")) {
        return Promise.resolve(
          jsonResponse({
            invoices: [{ ...page1[0], id: "inv-26", invoice_number: "INV-26" }],
            limit: 25,
            offset: 25,
          })
        );
      }
      if (url.startsWith("/api/v1/invoices")) {
        return Promise.resolve(
          jsonResponse({ invoices: page1, limit: 25, offset: 0 })
        );
      }
      return Promise.resolve(
        jsonResponse({ clients: [], limit: 100, offset: 0 })
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <WorkspaceProvider>
        <InvoicesPage />
      </WorkspaceProvider>
    );

    await waitFor(() => {
      expect(screen.getByText("INV-1")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /next/i }));
    await waitFor(() => {
      expect(screen.getByText("INV-26")).toBeInTheDocument();
    });
  });

  it("renders image preview, revokes object URL on unmount, and renders grounded/ambiguous/manual evidence", async () => {
    const createSpy = vi
      .spyOn(URL, "createObjectURL")
      .mockReturnValue("blob:mock-doc-url");
    const revokeSpy = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});

    const fetchMock = vi.fn().mockResolvedValue(
      new Response(new Blob([new Uint8Array([137, 80, 78, 71])], { type: "image/png" }), {
        status: 200,
        headers: { "Content-Type": "image/png" },
      })
    );
    vi.stubGlobal("fetch", fetchMock);

    const { rerender, unmount } = render(
      <DocumentEvidenceViewer
        orgId="org-1"
        documentId="doc-1"
        selectedFieldPath="totals.grand_total"
        isManuallyEdited={false}
        groundingError={null}
        extractionResultId="ext-12345678"
        groundingResultId="grd-12345678"
        activeField={{
          field_path: "totals.grand_total",
          proposed_value: "45430.00",
          status: "grounded",
          matched_text: "45,430.00",
          page_index: 0,
          bboxes: [{ x0: 0.68, y0: 0.78, x1: 0.92, y1: 0.83 }],
          ocr_confidence: 0.95,
          match_method: "normalized",
          ambiguity_reason: null,
          candidates: [],
        }}
      />
    );

    await waitFor(() => {
      expect(screen.getByTestId("evidence-bbox")).toBeInTheDocument();
    });
    expect(createSpy).toHaveBeenCalledTimes(1);

    // Ambiguous field -> candidate overlays
    rerender(
      <DocumentEvidenceViewer
        orgId="org-1"
        documentId="doc-1"
        selectedFieldPath="header.invoice_date"
        isManuallyEdited={false}
        groundingError={null}
        extractionResultId="ext-12345678"
        groundingResultId="grd-12345678"
        activeField={{
          field_path: "header.invoice_date",
          proposed_value: "2027-01-01",
          status: "ambiguous",
          matched_text: null,
          page_index: null,
          bboxes: [],
          ocr_confidence: null,
          match_method: "none",
          ambiguity_reason: "Multiple dates found",
          candidates: [
            {
              matched_text: "2027-01-01",
              page_index: 0,
              bboxes: [{ x0: 0.1, y0: 0.2, x1: 0.2, y1: 0.24 }],
              ocr_confidence: 0.9,
              match_method: "exact",
              similarity: 1.0,
            },
            {
              matched_text: "2027-01-15",
              page_index: 0,
              bboxes: [{ x0: 0.3, y0: 0.2, x1: 0.4, y1: 0.24 }],
              ocr_confidence: 0.88,
              match_method: "fuzzy",
              similarity: 0.8,
            },
          ],
        }}
      />
    );
    expect(screen.getAllByTestId("evidence-candidate-bbox")).toHaveLength(2);

    // Manually edited -> suppresses AI boxes
    rerender(
      <DocumentEvidenceViewer
        orgId="org-1"
        documentId="doc-1"
        selectedFieldPath="totals.grand_total"
        isManuallyEdited={true}
        groundingError={null}
        extractionResultId="ext-12345678"
        groundingResultId="grd-12345678"
        activeField={{
          field_path: "totals.grand_total",
          proposed_value: "45430.00",
          status: "grounded",
          matched_text: "45,430.00",
          page_index: 0,
          bboxes: [{ x0: 0.68, y0: 0.78, x1: 0.92, y1: 0.83 }],
          ocr_confidence: 0.95,
          match_method: "normalized",
          ambiguity_reason: null,
          candidates: [],
        }}
      />
    );
    expect(screen.queryByTestId("evidence-bbox")).not.toBeInTheDocument();
    expect(screen.getByText("Manual edit · Not AI-grounded")).toBeInTheDocument();

    unmount();
    expect(revokeSpy).toHaveBeenCalledWith("blob:mock-doc-url");
  });

  it("handles correction payload, 409 conflict, approval, and finalized lock", async () => {
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:inv-doc");
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});

    let patchBody: Record<string, unknown> | null = null;
    let patchCount = 0;

    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/v1/organizations") {
        return Promise.resolve(
          jsonResponse({
            organizations: [
              {
                organization_id: "org-1",
                organization_name: "Org One",
                role: "accountant",
              },
            ],
          })
        );
      }
      if (url === "/api/v1/invoices/inv-1" && (!init?.method || init.method === "GET")) {
        return Promise.resolve(jsonResponse(makeInvoiceDetail()));
      }
      if (url === "/api/v1/invoices/inv-1/grounding") {
        return Promise.resolve(
          jsonResponse({
            invoice_id: "inv-1",
            document_id: "doc-1",
            grounding_result_id: "grd-11111111",
            schema_version: "1.0",
            extraction_schema_version: "1.0",
            preprocessing_schema_version: "1.0",
            fields: [
              {
                field_path: "totals.grand_total",
                proposed_value: "45430.00",
                status: "grounded",
                matched_text: "45,430.00",
                page_index: 0,
                bboxes: [{ x0: 0.68, y0: 0.78, x1: 0.92, y1: 0.83 }],
                ocr_confidence: 0.94,
                match_method: "normalized",
                ambiguity_reason: null,
                candidates: [],
              },
            ],
            summary: {
              total_fields: 1,
              grounded_count: 1,
              ambiguous_count: 0,
              ungrounded_count: 0,
              missing_count: 0,
            },
          })
        );
      }
      if (url === "/api/v1/documents/doc-1/file") {
        return Promise.resolve(
          new Response(new Blob([new Uint8Array([137, 80, 78, 71])], { type: "image/png" }), {
            status: 200,
            headers: { "Content-Type": "image/png" },
          })
        );
      }
      if (url === "/api/v1/invoices/inv-1" && init?.method === "PATCH") {
        patchCount += 1;
        patchBody = JSON.parse(String(init.body)) as Record<string, unknown>;
        if (patchCount === 1) {
          return Promise.resolve(
            jsonResponse(
              { detail: "Version conflict: expected 1, current is 2." },
              409
            )
          );
        }
        return Promise.resolve(
          jsonResponse(
            makeInvoiceDetail({
              version: 2,
              grand_total_paise: 4550000,
              has_manual_corrections: true,
              revalidated_version: 2,
              revalidated_at: "2027-01-02T00:00:00Z",
              validation_status: "valid",
            })
          )
        );
      }
      if (url === "/api/v1/invoices/inv-1/approve" && init?.method === "POST") {
        return Promise.resolve(
          jsonResponse(
            makeInvoiceDetail({
              status: "approved",
              version: 3,
              approved_at: "2027-01-02T01:00:00Z",
            })
          )
        );
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <WorkspaceProvider>
        <InvoiceReviewWorkspacePage />
      </WorkspaceProvider>
    );

    await waitFor(() => {
      expect(screen.getByText("Invoice Review")).toBeInTheDocument();
    });

    // Edit Grand Total
    const grandInput = screen.getByDisplayValue("45430.00");
    fireEvent.change(grandInput, { target: { value: "45500.00" } });

    // Save & Revalidate -> 409 preserves unsaved edit
    fireEvent.click(screen.getByRole("button", { name: /save & revalidate/i }));

    await waitFor(() => {
      expect(screen.getByText(/409 Stale Version:/i)).toBeInTheDocument();
    });
    expect(screen.getByDisplayValue("45500.00")).toBeInTheDocument();
    expect(patchBody).toMatchObject({
      expected_version: 1,
      grand_total: "45500.00",
    });
    expect(patchBody).not.toHaveProperty("grand_total_paise");

    // Save again -> succeeds v2
    fireEvent.click(screen.getByRole("button", { name: /save & revalidate/i }));
    await waitFor(() => {
      expect(screen.getByText(/v2 ·/i)).toBeInTheDocument();
    });

    // Approve -> locked
    fireEvent.click(screen.getByRole("button", { name: /approve invoice/i }));
    const dialog = screen.getByRole("dialog");
    fireEvent.click(
      within(dialog).getByRole("button", { name: /approve invoice/i })
    );

    await waitFor(() => {
      expect(screen.getByText("Immutable")).toBeInTheDocument();
    });
    expect(
      screen.getByRole("button", { name: /approve invoice/i })
    ).toBeDisabled();
  });
});
