import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import OverviewPage from "@/app/page";
import { WorkspaceProvider } from "@/components/providers/WorkspaceProvider";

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

describe("OverviewPage (Live Audit Desk Dashboard)", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it("renders empty state when organization has zero invoices and zero clients", async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/v1/organizations") {
        return Promise.resolve(
          jsonResponse({
            organizations: [
              {
                organization_id: "org-1",
                organization_name: "Empty Org",
                role: "owner",
              },
            ],
          })
        );
      }
      if (url.startsWith("/api/v1/invoices")) {
        return Promise.resolve(
          jsonResponse({ invoices: [], limit: 100, offset: 0 })
        );
      }
      if (url.startsWith("/api/v1/clients")) {
        return Promise.resolve(
          jsonResponse({ clients: [], limit: 100, offset: 0 })
        );
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <WorkspaceProvider>
        <OverviewPage />
      </WorkspaceProvider>
    );

    await waitFor(() => {
      expect(
        screen.getByText("No invoices in this organization yet")
      ).toBeInTheDocument();
    });
    expect(screen.getByText("0 / 0")).toBeInTheDocument();
  });

  it("survives partial API failure (clients fail while invoices succeed) and links to invoice review", async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/v1/organizations") {
        return Promise.resolve(
          jsonResponse({
            organizations: [
              {
                organization_id: "org-1",
                organization_name: "Mehta & Co",
                role: "accountant",
              },
            ],
          })
        );
      }
      if (url.startsWith("/api/v1/invoices")) {
        return Promise.resolve(
          jsonResponse({
            invoices: [
              {
                id: "inv-99",
                org_id: "org-1",
                client_id: "cli-1",
                document_id: "doc-1",
                status: "needs_review",
                version: 1,
                routing_outcome: "high_risk_review",
                validation_status: "invalid",
                has_manual_corrections: false,
                supplier_name: "Kaveri Office Supplies",
                supplier_gstin: "29AAACK1234F1Z5",
                invoice_number: "INV-2027-0842",
                invoice_date: "2027-01-01",
                grand_total_paise: 4554800,
                currency: "INR",
                created_at: "2027-01-01T00:00:00Z",
                updated_at: "2027-01-01T00:00:00Z",
              },
            ],
            limit: 100,
            offset: 0,
          })
        );
      }
      if (url.startsWith("/api/v1/clients")) {
        return Promise.resolve(
          jsonResponse({ detail: "Client DB timeout" }, 500)
        );
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <WorkspaceProvider>
        <OverviewPage />
      </WorkspaceProvider>
    );

    await waitFor(() => {
      expect(screen.getByText("INV-2027-0842")).toBeInTheDocument();
    });

    const link = screen.getByRole("link", { name: "INV-2027-0842" });
    expect(link).toHaveAttribute("href", "/invoices/inv-99");
    expect(screen.getByText("₹45,548.00")).toBeInTheDocument();
    expect(
      screen.getByText(/Clients unavailable: Client DB timeout/)
    ).toBeInTheDocument();
  });

  it("ignores stale responses when switching organizations", async () => {
    let resolveOrg1Invoices!: (res: Response) => void;

    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const headers = (init?.headers ?? {}) as Record<string, string>;
      const orgId = headers["X-Org-Id"];

      if (url === "/api/v1/organizations") {
        return Promise.resolve(
          jsonResponse({
            organizations: [
              {
                organization_id: "org-1",
                organization_name: "Org One",
                role: "owner",
              },
              {
                organization_id: "org-2",
                organization_name: "Org Two",
                role: "owner",
              },
            ],
          })
        );
      }

      if (url.startsWith("/api/v1/invoices") && orgId === "org-1") {
        return new Promise<Response>((resolve) => {
          resolveOrg1Invoices = resolve;
        });
      }

      if (url.startsWith("/api/v1/invoices") && orgId === "org-2") {
        return Promise.resolve(
          jsonResponse({
            invoices: [
              {
                id: "inv-org2",
                org_id: "org-2",
                client_id: "cli-2",
                document_id: "doc-2",
                status: "needs_review",
                version: 1,
                routing_outcome: "manual_review_required",
                validation_status: "warning",
                has_manual_corrections: false,
                supplier_name: "Org Two Supplier",
                supplier_gstin: null,
                invoice_number: "ORG2-INV-1",
                invoice_date: "2027-01-02",
                grand_total_paise: 120000,
                currency: "INR",
                created_at: "2027-01-02T00:00:00Z",
                updated_at: "2027-01-02T00:00:00Z",
              },
            ],
            limit: 100,
            offset: 0,
          })
        );
      }

      return Promise.resolve(
        jsonResponse({ clients: [], limit: 100, offset: 0 })
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    // Render a small org-switch button alongside OverviewPage
    const { useWorkspace } = await import(
      "@/components/providers/WorkspaceProvider"
    );
    function SwitchHelper() {
      const { setActiveOrgId } = useWorkspace();
      return (
        <button type="button" onClick={() => setActiveOrgId("org-2")}>
          Switch to Org 2
        </button>
      );
    }

    render(
      <WorkspaceProvider>
        <SwitchHelper />
        <OverviewPage />
      </WorkspaceProvider>
    );

    await waitFor(() => {
      expect(screen.getByText("Org One")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText("Switch to Org 2"));

    await waitFor(() => {
      expect(screen.getByText("ORG2-INV-1")).toBeInTheDocument();
    });

    // Now resolve the slow Org 1 response; it must NOT overwrite Org 2
    resolveOrg1Invoices(
      jsonResponse({
        invoices: [
          {
            id: "inv-org1",
            org_id: "org-1",
            client_id: "cli-1",
            document_id: "doc-1",
            status: "needs_review",
            version: 1,
            routing_outcome: "manual_review_required",
            validation_status: "warning",
            has_manual_corrections: false,
            supplier_name: "Org One Stale",
            supplier_gstin: null,
            invoice_number: "ORG1-STALE",
            invoice_date: "2027-01-01",
            grand_total_paise: 50000,
            currency: "INR",
            created_at: "2027-01-01T00:00:00Z",
            updated_at: "2027-01-01T00:00:00Z",
          },
        ],
        limit: 100,
        offset: 0,
      })
    );

    await waitFor(() => {
      expect(screen.queryByText("ORG1-STALE")).not.toBeInTheDocument();
      expect(screen.getByText("ORG2-INV-1")).toBeInTheDocument();
    });
  });
});
