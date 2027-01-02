import React from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SessionGate } from "@/components/auth/SessionGate";
import { AppShell } from "@/components/layout/AppShell";
import {
  useWorkspace,
  WorkspaceProvider,
} from "@/components/providers/WorkspaceProvider";

vi.mock("next/navigation", () => ({
  usePathname: () => "/",
}));

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function WorkspaceProbe() {
  const { authStatus, activeOrgId, organizations, setActiveOrgId } =
    useWorkspace();
  return (
    <div>
      <div data-testid="auth-status">{authStatus}</div>
      <div data-testid="active-org">{activeOrgId ?? "none"}</div>
      <div data-testid="org-count">{organizations.length}</div>
      <button type="button" onClick={() => setActiveOrgId("invalid-org")}>
        Select invalid
      </button>
      <SessionGate
        unauthenticatedTitle="Please sign in"
        unauthenticatedDescription="Sign in required"
      >
        <div data-testid="protected-content">Protected OK</div>
      </SessionGate>
    </div>
  );
}

describe("WorkspaceProvider, SessionGate, and AppShell auth flows", () => {
  beforeEach(() => {
    window.localStorage.clear();
    document.cookie =
      "billbridge_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
  });

  it("restores session on reload and falls back when persisted org is invalid", async () => {
    window.localStorage.setItem("billbridge_active_org_id", "stale-org-id");

    const fetchMock = vi.fn().mockResolvedValueOnce(
      jsonResponse({
        organizations: [
          {
            organization_id: "org-1",
            organization_name: "Alpha Org",
            role: "owner",
          },
          {
            organization_id: "org-2",
            organization_name: "Beta Org",
            role: "accountant",
          },
        ],
      })
    );
    vi.stubGlobal("fetch", fetchMock);

    render(
      <WorkspaceProvider>
        <WorkspaceProbe />
      </WorkspaceProvider>
    );

    expect(screen.getByText("Validating session...")).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByTestId("auth-status")).toHaveTextContent(
        "authenticated"
      );
    });

    expect(screen.getByTestId("active-org")).toHaveTextContent("org-1");
    expect(window.localStorage.getItem("billbridge_active_org_id")).toBe(
      "org-1"
    );
    expect(screen.getByTestId("protected-content")).toBeInTheDocument();

    // Rejects selecting an organization not in the backend list
    fireEvent.click(screen.getByText("Select invalid"));
    expect(screen.getByTestId("active-org")).toHaveTextContent("org-1");
  });

  it("handles expired session (401) and clears persisted org", async () => {
    window.localStorage.setItem("billbridge_active_org_id", "org-1");
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse({ detail: "Not authenticated." }, 401));
    vi.stubGlobal("fetch", fetchMock);

    render(
      <WorkspaceProvider>
        <WorkspaceProbe />
      </WorkspaceProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId("auth-status")).toHaveTextContent(
        "unauthenticated"
      );
    });
    expect(screen.getByText("Please sign in")).toBeInTheDocument();
    expect(window.localStorage.getItem("billbridge_active_org_id")).toBeNull();
  });

  it("distinguishes backend unavailable (offline) from unauthenticated", async () => {
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new TypeError("Failed to fetch"));
    vi.stubGlobal("fetch", fetchMock);

    render(
      <WorkspaceProvider>
        <WorkspaceProbe />
      </WorkspaceProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId("auth-status")).toHaveTextContent("offline");
    });
    expect(screen.getByText("BillBridge API is unavailable")).toBeInTheDocument();
  });

  it("supports login, invalid login feedback, registration, org switching, and logout error handling", async () => {
    const fetchMock = vi
      .fn()
      // Initial hydration -> unauthenticated
      .mockResolvedValueOnce(jsonResponse({ detail: "Unauthorized" }, 401))
      // Invalid login attempt -> 401
      .mockResolvedValueOnce(
        jsonResponse({ detail: "Invalid email or password." }, 401)
      )
      // Successful login -> 200
      .mockResolvedValueOnce(
        jsonResponse({
          user_id: "user-1",
          email: "ananya@example.com",
          full_name: "Ananya",
        })
      )
      // Hydration after login
      .mockResolvedValueOnce(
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
              role: "accountant",
            },
          ],
        })
      )
      // Logout failure -> 500 (must NOT clear state)
      .mockResolvedValueOnce(jsonResponse({ detail: "Logout failed" }, 500))
      // Logout success -> 200
      .mockResolvedValueOnce(jsonResponse({ status: "logged_out" }, 200));

    vi.stubGlobal("fetch", fetchMock);

    render(
      <WorkspaceProvider>
        <AppShell>
          <WorkspaceProbe />
        </AppShell>
      </WorkspaceProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId("auth-status")).toHaveTextContent(
        "unauthenticated"
      );
    });

    // Open sign-in modal
    fireEvent.click(screen.getAllByRole("button", { name: /sign in/i })[0]);

    const dialog = screen.getByRole("dialog");
    const emailInput = within(dialog).getByPlaceholderText("accountant@company.in");
    const passwordInput = dialog.querySelector(
      'input[type="password"]'
    ) as HTMLInputElement;
    const submitBtn = dialog.querySelector(
      'button[type="submit"]'
    ) as HTMLButtonElement;

    fireEvent.change(emailInput, { target: { value: "ananya@example.com" } });
    fireEvent.change(passwordInput, { target: { value: "wrongpass" } });
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(
        screen.getByText("Invalid email or password.")
      ).toBeInTheDocument();
    });

    // Retry with valid password
    fireEvent.change(passwordInput, { target: { value: "correctpass123" } });
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(screen.getByTestId("auth-status")).toHaveTextContent(
        "authenticated"
      );
    });

    // Switch organization via select
    const select = screen.getByLabelText("Select active organization");
    fireEvent.change(select, { target: { value: "org-2" } });
    expect(screen.getByTestId("active-org")).toHaveTextContent("org-2");

    // Attempt logout -> 500 error preserves authenticated state
    fireEvent.click(screen.getByRole("button", { name: /sign out/i }));
    const confirmBtns = screen.getAllByRole("button", { name: /sign out/i });
    fireEvent.click(confirmBtns[confirmBtns.length - 1]);

    await waitFor(() => {
      expect(screen.getByText("Logout failed")).toBeInTheDocument();
    });
    expect(screen.getByTestId("auth-status")).toHaveTextContent(
      "authenticated"
    );

    // Retry logout -> 200 clears state
    const retryBtns = screen.getAllByRole("button", { name: /sign out/i });
    await act(async () => {
      fireEvent.click(retryBtns[retryBtns.length - 1]);
    });

    await waitFor(() => {
      expect(screen.getByTestId("auth-status")).toHaveTextContent(
        "unauthenticated"
      );
    });
  });

  it("handles registration duplicate email (409) and successful bootstrap", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse({ detail: "Unauthorized" }, 401))
      // Duplicate email -> 409
      .mockResolvedValueOnce(
        jsonResponse(
          { detail: "An account with this email already exists." },
          409
        )
      )
      // Successful register -> 201
      .mockResolvedValueOnce(
        jsonResponse(
          {
            user_id: "user-2",
            email: "new@example.com",
            full_name: "Ravi",
            organization_id: "org-new",
            organization_name: "Ravi & Co",
            role: "owner",
          },
          201
        )
      )
      // Auto login -> 200
      .mockResolvedValueOnce(
        jsonResponse({
          user_id: "user-2",
          email: "new@example.com",
          full_name: "Ravi",
        })
      )
      // Org list -> 200
      .mockResolvedValueOnce(
        jsonResponse({
          organizations: [
            {
              organization_id: "org-new",
              organization_name: "Ravi & Co",
              role: "owner",
            },
          ],
        })
      );

    vi.stubGlobal("fetch", fetchMock);

    render(
      <WorkspaceProvider>
        <AppShell>
          <WorkspaceProbe />
        </AppShell>
      </WorkspaceProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId("auth-status")).toHaveTextContent(
        "unauthenticated"
      );
    });

    fireEvent.click(screen.getByRole("button", { name: /create account/i }));

    const dialog = screen.getByRole("dialog");
    fireEvent.change(
      within(dialog).getByPlaceholderText("Mehta & Co. Chartered Accountants"),
      { target: { value: "Ravi & Co" } }
    );
    fireEvent.change(within(dialog).getByPlaceholderText("accountant@company.in"), {
      target: { value: "new@example.com" },
    });
    const pwInputs = dialog.querySelectorAll('input[type="password"]');
    fireEvent.change(pwInputs[0], { target: { value: "securepass123" } });
    fireEvent.change(pwInputs[1], { target: { value: "securepass123" } });

    const submitBtn = dialog.querySelector(
      'button[type="submit"]'
    ) as HTMLButtonElement;
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(
        screen.getByText("An account with this email already exists.")
      ).toBeInTheDocument();
    });

    // Submit again -> succeeds
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(screen.getByTestId("auth-status")).toHaveTextContent(
        "authenticated"
      );
    });
    expect(screen.getByTestId("active-org")).toHaveTextContent("org-new");
  });
});
