import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, setUnauthorizedHandler } from "@/lib/api/client";

describe("API client CSRF, cookies, and error handling", () => {
  beforeEach(() => {
    document.cookie = "billbridge_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
    setUnauthorizedHandler(null);
  });

  it("includes credentials and omits X-CSRF-Token on GET requests", async () => {
    document.cookie = "billbridge_csrf=csrf-secret-123; path=/";
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ organizations: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    );
    vi.stubGlobal("fetch", fetchMock);

    await api.listOrganizations();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(init.credentials).toBe("include");
    expect(init.method).toBe("GET");
    const headers = init.headers as Record<string, string>;
    expect(headers["X-CSRF-Token"]).toBeUndefined();
    expect(headers["X-Org-Id"]).toBeUndefined();
  });

  it("attaches X-CSRF-Token and X-Org-Id on state-changing tenant requests", async () => {
    document.cookie = "billbridge_csrf=csrf-token-abc; path=/";
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          id: "cli-1",
          org_id: "org-1",
          name: "Acme",
          gstin: null,
          state_code: null,
          ledger_mapping: {},
          archived_at: null,
          created_at: "2027-01-01T00:00:00Z",
        }),
        { status: 201, headers: { "Content-Type": "application/json" } }
      )
    );
    vi.stubGlobal("fetch", fetchMock);

    await api.createClient("org-1", { name: "Acme" });

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/clients");
    expect(init.credentials).toBe("include");
    expect(init.method).toBe("POST");
    const headers = init.headers as Record<string, string>;
    expect(headers["X-CSRF-Token"]).toBe("csrf-token-abc");
    expect(headers["X-Org-Id"]).toBe("org-1");
  });

  it("triggers unauthorized handler on 401 from tenant endpoints and parses 422 array errors", async () => {
    const onUnauthorized = vi.fn();
    setUnauthorizedHandler(onUnauthorized);

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Session expired." }), {
          status: 401,
          headers: { "Content-Type": "application/json" },
        })
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: [{ loc: ["body", "password"], msg: "String should have at least 8 characters" }],
          }),
          { status: 422, headers: { "Content-Type": "application/json" } }
        )
      );
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.listClients("org-1")).rejects.toThrow("Session expired.");
    expect(onUnauthorized).toHaveBeenCalledTimes(1);

    await expect(
      api.register({
        email: "a@b.com",
        password: "short",
        organization_name: "Org",
      })
    ).rejects.toMatchObject({
      name: "ApiError",
      status: 422,
      message: "String should have at least 8 characters",
    } satisfies Partial<ApiError>);
  });
});
