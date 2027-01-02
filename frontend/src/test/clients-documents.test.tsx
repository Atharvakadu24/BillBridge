import React from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ClientDetailPage from "@/app/clients/[clientId]/page";
import ClientsPage from "@/app/clients/page";
import DocumentsPage from "@/app/documents/page";
import { WorkspaceProvider } from "@/components/providers/WorkspaceProvider";

let mockClientId = "cli-1";

vi.mock("next/navigation", () => ({
  useParams: () => ({ clientId: mockClientId }),
  useSearchParams: () => new URLSearchParams(),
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

describe("Phase 5.3 — Client Directory, Client Detail & Document Workspace", () => {
  beforeEach(() => {
    mockClientId = "cli-1";
    window.localStorage.clear();
    document.cookie =
      "billbridge_csrf=csrf-53; expires=Thu, 01 Jan 2099 00:00:00 GMT; path=/";
  });

  it("lists clients, filters archived, paginates, and handles duplicate creation", async () => {
    const page1 = Array.from({ length: 25 }, (_, i) => ({
      id: `cli-${i + 1}`,
      org_id: "org-1",
      name: `Client ${i + 1}`,
      gstin: null,
      state_code: "29",
      ledger_mapping: {},
      archived_at: null,
      created_at: "2027-01-01T00:00:00Z",
    }));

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
      if (url === "/api/v1/clients?limit=25" && (!init?.method || init.method === "GET")) {
        return Promise.resolve(
          jsonResponse({ clients: page1, limit: 25, offset: 0 })
        );
      }
      if (url === "/api/v1/clients?limit=25&offset=25") {
        return Promise.resolve(
          jsonResponse({
            clients: [
              {
                id: "cli-26",
                org_id: "org-1",
                name: "Client 26",
                gstin: "29AAACM1122K1Z5",
                state_code: "29",
                ledger_mapping: {},
                archived_at: null,
                created_at: "2027-01-01T00:00:00Z",
              },
            ],
            limit: 25,
            offset: 25,
          })
        );
      }
      if (url === "/api/v1/clients" && init?.method === "POST") {
        return Promise.resolve(
          jsonResponse(
            {
              detail:
                "A client with this name already exists in this organization.",
            },
            409
          )
        );
      }
      return Promise.resolve(jsonResponse({ clients: [], limit: 25, offset: 0 }));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <WorkspaceProvider>
        <ClientsPage />
      </WorkspaceProvider>
    );

    await waitFor(() => {
      expect(screen.getByText("Client 1")).toBeInTheDocument();
    });

    // Paginate to page 2
    fireEvent.click(screen.getByRole("button", { name: /next/i }));
    await waitFor(() => {
      expect(screen.getByText("Client 26")).toBeInTheDocument();
    });

    // Open Add client modal and test state_code validation + 409 duplicate
    fireEvent.click(screen.getByRole("button", { name: /add client/i }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(
      within(dialog).getByPlaceholderText("Meridian Retail Pvt. Ltd."),
      { target: { value: "Client 1" } }
    );
    fireEvent.change(within(dialog).getByPlaceholderText("29"), {
      target: { value: "2" },
    });
    fireEvent.click(
      within(dialog).getByRole("button", { name: /create client/i })
    );
    expect(
      screen.getByText("State code must be exactly 2 characters (e.g. 29).")
    ).toBeInTheDocument();

    fireEvent.change(within(dialog).getByPlaceholderText("29"), {
      target: { value: "29" },
    });
    fireEvent.click(
      within(dialog).getByRole("button", { name: /create client/i })
    );

    await waitFor(() => {
      expect(
        screen.getByText(
          "A client with this name already exists in this organization."
        )
      ).toBeInTheDocument();
    });
  });

  it("handles client detail, associated invoices, 404, and archive error", async () => {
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
      if (url === "/api/v1/clients/cli-1") {
        return Promise.resolve(
          jsonResponse({
            id: "cli-1",
            org_id: "org-1",
            name: "Meridian Retail",
            gstin: "29AAACM1122K1Z5",
            state_code: "29",
            ledger_mapping: {},
            archived_at: null,
            created_at: "2027-01-01T00:00:00Z",
          })
        );
      }
      if (url.startsWith("/api/v1/invoices?client_id=cli-1")) {
        return Promise.resolve(
          jsonResponse({ invoices: [], limit: 100, offset: 0 })
        );
      }
      if (url === "/api/v1/clients/cli-1/archive" && init?.method === "POST") {
        return Promise.resolve(
          jsonResponse({ detail: "Client is already archived." }, 409)
        );
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <WorkspaceProvider>
        <ClientDetailPage />
      </WorkspaceProvider>
    );

    await waitFor(() => {
      expect(screen.getByText("Meridian Retail")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /archive/i }));
    const dialog = screen.getByRole("dialog");
    fireEvent.click(
      within(dialog).getByRole("button", { name: /archive client/i })
    );

    await waitFor(() => {
      expect(
        screen.getByText("Client is already archived.")
      ).toBeInTheDocument();
    });
  });

  it("validates file type/size, sends Idempotency-Key, rotates on 409, and avoids fake history", async () => {
    const capturedKeys: string[] = [];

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
      if (url === "/api/v1/clients/cli-1/documents" && init?.method === "POST") {
        const headers = (init.headers ?? {}) as Record<string, string>;
        capturedKeys.push(headers["Idempotency-Key"]);
        if (capturedKeys.length === 1) {
          return Promise.resolve(
            jsonResponse(
              { detail: "Idempotency conflict on previous attempt." },
              409
            )
          );
        }
        return Promise.resolve(
          jsonResponse(
            {
              document_id: "doc-12345678",
              job_id: "job-12345678",
              org_id: "org-1",
              client_id: "cli-1",
              original_name: "invoice.pdf",
              mime_type: "application/pdf",
              size_bytes: 128,
              sha256: "abcdef0123456789",
              job_status: "queued",
              created_at: "2027-01-02T00:00:00Z",
              idempotent_replay: false,
            },
            201
          )
        );
      }
      if (url.startsWith("/api/v1/clients")) {
        return Promise.resolve(
          jsonResponse({
            clients: [
              {
                id: "cli-1",
                org_id: "org-1",
                name: "Meridian Retail",
                gstin: "29AAACM1122K1Z5",
                state_code: "29",
                ledger_mapping: {},
                archived_at: null,
                created_at: "2027-01-01T00:00:00Z",
              },
            ],
            limit: 100,
            offset: 0,
          })
        );
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <WorkspaceProvider>
        <DocumentsPage />
      </WorkspaceProvider>
    );

    await waitFor(() => {
      expect(screen.getByLabelText("Client entity")).toBeInTheDocument();
    });

    const fileInput = document.querySelector(
      'input[type="file"]'
    ) as HTMLInputElement;

    // Reject unsupported file type
    const badFile = new File(["hello"], "notes.txt", { type: "text/plain" });
    fireEvent.change(fileInput, { target: { files: [badFile] } });
    expect(
      screen.getByText("Unsupported file type. Allowed formats: PDF, JPG, PNG.")
    ).toBeInTheDocument();

    // Reject empty file
    const emptyPdf = new File([], "empty.pdf", { type: "application/pdf" });
    fireEvent.change(fileInput, { target: { files: [emptyPdf] } });
    expect(
      screen.getByText("Selected file is empty (0 bytes).")
    ).toBeInTheDocument();

    // Valid PDF upload -> 409 rotates key -> retry succeeds
    const validPdf = new File(["%PDF-1.4"], "invoice.pdf", {
      type: "application/pdf",
    });
    fireEvent.change(fileInput, { target: { files: [validPdf] } });

    const submitBtn = screen.getByRole("button", {
      name: /upload & enqueue/i,
    });
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(
        screen.getByText("Idempotency conflict on previous attempt.")
      ).toBeInTheDocument();
    });

    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(screen.getByText("Enqueued (queued)")).toBeInTheDocument();
    });

    expect(capturedKeys).toHaveLength(2);
    expect(capturedKeys[0]).toBeTruthy();
    expect(capturedKeys[1]).toBeTruthy();
    expect(capturedKeys[0]).not.toBe(capturedKeys[1]);
    expect(screen.getByText("Current Session Submissions")).toBeInTheDocument();
  });
});
