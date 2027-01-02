import type {
  ClientCreatePayload,
  ClientListResponse,
  ClientResponse,
  DocumentListResponse,
  DocumentUploadResponse,
  InvoiceCorrectionPayload,
  InvoiceDetail,
  InvoiceGroundingResponse,
  InvoiceListResponse,
  LoginResponse,
  OrganizationListResponse,
  RegisterResponse,
} from "./types";

const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "") ?? "";

export class ApiError extends Error {
  status: number;
  detail: unknown;

  constructor(status: number, message: string, detail: unknown = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

let unauthorizedHandler: (() => void) | null = null;

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

function readCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = new RegExp(`(?:^|; )${escaped}=([^;]*)`).exec(document.cookie);
  return match ? decodeURIComponent(match[1]) : null;
}

function extractErrorMessage(payload: unknown, status: number): string {
  if (payload && typeof payload === "object" && "detail" in payload) {
    const detail = (payload as { detail: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) {
      return detail;
    }
    if (
      detail &&
      typeof detail === "object" &&
      !Array.isArray(detail) &&
      "message" in detail &&
      typeof (detail as { message: unknown }).message === "string"
    ) {
      return (detail as { message: string }).message;
    }
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0];
      if (
        first &&
        typeof first === "object" &&
        "msg" in first &&
        typeof (first as { msg: unknown }).msg === "string"
      ) {
        return (first as { msg: string }).msg;
      }
    }
  }
  return `Request failed (${status})`;
}

async function request<T>(
  path: string,
  options: {
    method?: "GET" | "POST" | "PATCH" | "DELETE";
    orgId?: string | null;
    body?: unknown;
    formData?: FormData;
    headers?: Record<string, string>;
    skipUnauthorizedHandler?: boolean;
  } = {}
): Promise<T> {
  const method = options.method ?? "GET";
  const headers: Record<string, string> = {
    ...(options.headers ?? {}),
  };

  if (options.orgId) {
    headers["X-Org-Id"] = options.orgId;
  }

  if (method !== "GET") {
    const csrfToken = readCookie("billbridge_csrf") ?? "";
    if (csrfToken) {
      headers["X-CSRF-Token"] = csrfToken;
    }
  }

  let body: BodyInit | undefined;
  if (options.formData) {
    body = options.formData;
  } else if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.body);
  }

  const res = await fetch(`${API_BASE}${path}`, {
    method,
    credentials: "include",
    headers,
    body,
  });

  if (!res.ok) {
    let payload: unknown = null;
    try {
      payload = await res.json();
    } catch {
      // Ignore non-JSON error bodies
    }
    const message = extractErrorMessage(payload, res.status);
    if (res.status === 401 && !options.skipUnauthorizedHandler) {
      unauthorizedHandler?.();
    }
    throw new ApiError(res.status, message, payload);
  }

  return (await res.json()) as T;
}

export const api = {
  login(email: string, password: string) {
    return request<LoginResponse>("/api/v1/auth/login", {
      method: "POST",
      body: { email, password },
      skipUnauthorizedHandler: true,
    });
  },

  register(payload: {
    email: string;
    password: string;
    organization_name: string;
    full_name?: string;
  }) {
    return request<RegisterResponse>("/api/v1/auth/register", {
      method: "POST",
      body: payload,
      skipUnauthorizedHandler: true,
    });
  },

  logout() {
    return request<{ status: string }>("/api/v1/auth/logout", {
      method: "POST",
      skipUnauthorizedHandler: true,
    });
  },

  listOrganizations() {
    return request<OrganizationListResponse>("/api/v1/organizations", {
      skipUnauthorizedHandler: true,
    });
  },

  listClients(
    orgId: string,
    params: { includeArchived?: boolean; limit?: number; offset?: number } = {}
  ) {
    const query = new URLSearchParams();
    if (params.includeArchived) query.set("include_archived", "true");
    if (params.limit) query.set("limit", String(params.limit));
    if (params.offset) query.set("offset", String(params.offset));
    const qs = query.toString();
    return request<ClientListResponse>(
      `/api/v1/clients${qs ? `?${qs}` : ""}`,
      { orgId }
    );
  },

  getClient(orgId: string, clientId: string) {
    return request<ClientResponse>(`/api/v1/clients/${clientId}`, { orgId });
  },

  createClient(orgId: string, payload: ClientCreatePayload) {
    return request<ClientResponse>("/api/v1/clients", {
      method: "POST",
      orgId,
      body: payload,
    });
  },

  archiveClient(orgId: string, clientId: string) {
    return request<ClientResponse>(`/api/v1/clients/${clientId}/archive`, {
      method: "POST",
      orgId,
    });
  },

  uploadDocument(
    orgId: string,
    clientId: string,
    file: File,
    idempotencyKey: string
  ) {
    const formData = new FormData();
    formData.append("file", file);
    return request<DocumentUploadResponse>(
      `/api/v1/clients/${clientId}/documents`,
      {
        method: "POST",
        orgId,
        formData,
        headers: {
          "Idempotency-Key": idempotencyKey,
        },
      }
    );
  },

  listInvoices(
    orgId: string,
    params: {
      clientId?: string;
      status?: string;
      limit?: number;
      offset?: number;
    } = {}
  ) {
    const query = new URLSearchParams();
    if (params.clientId) query.set("client_id", params.clientId);
    if (params.status) query.set("status", params.status);
    if (params.limit) query.set("limit", String(params.limit));
    if (params.offset) query.set("offset", String(params.offset));
    const qs = query.toString();
    return request<InvoiceListResponse>(
      `/api/v1/invoices${qs ? `?${qs}` : ""}`,
      { orgId }
    );
  },

  getInvoice(orgId: string, invoiceId: string) {
    return request<InvoiceDetail>(`/api/v1/invoices/${invoiceId}`, { orgId });
  },

  correctInvoice(
    orgId: string,
    invoiceId: string,
    payload: InvoiceCorrectionPayload
  ) {
    return request<InvoiceDetail>(`/api/v1/invoices/${invoiceId}`, {
      method: "PATCH",
      orgId,
      body: payload,
    });
  },

  approveInvoice(orgId: string, invoiceId: string, expectedVersion: number) {
    return request<InvoiceDetail>(`/api/v1/invoices/${invoiceId}/approve`, {
      method: "POST",
      orgId,
      body: { expected_version: expectedVersion },
    });
  },

  rejectInvoice(
    orgId: string,
    invoiceId: string,
    expectedVersion: number,
    reason: string
  ) {
    return request<InvoiceDetail>(`/api/v1/invoices/${invoiceId}/reject`, {
      method: "POST",
      orgId,
      body: { expected_version: expectedVersion, reason },
    });
  },

  getInvoiceGrounding(orgId: string, invoiceId: string) {
    return request<InvoiceGroundingResponse>(
      `/api/v1/invoices/${invoiceId}/grounding`,
      { orgId }
    );
  },

  listDocuments(
    orgId: string,
    params: {
      clientId?: string;
      jobStatus?: string;
      limit?: number;
      offset?: number;
    } = {}
  ) {
    const query = new URLSearchParams();
    if (params.clientId) query.set("client_id", params.clientId);
    if (params.jobStatus) query.set("job_status", params.jobStatus);
    if (params.limit) query.set("limit", String(params.limit));
    if (params.offset) query.set("offset", String(params.offset));
    const qs = query.toString();
    return request<DocumentListResponse>(
      `/api/v1/documents${qs ? `?${qs}` : ""}`,
      { orgId }
    );
  },

  async fetchDocumentFile(
    orgId: string,
    documentId: string,
    signal?: AbortSignal
  ): Promise<{ blob: Blob; mimeType: string }> {
    const res = await fetch(`${API_BASE}/api/v1/documents/${documentId}/file`, {
      method: "GET",
      credentials: "include",
      headers: {
        "X-Org-Id": orgId,
      },
      signal,
    });
    if (!res.ok) {
      let payload: unknown = null;
      try {
        payload = await res.json();
      } catch {
        // Ignore non-JSON error bodies
      }
      const message = extractErrorMessage(payload, res.status);
      if (res.status === 401) {
        unauthorizedHandler?.();
      }
      throw new ApiError(res.status, message, payload);
    }
    const blob = await res.blob();
    const mimeType = res.headers.get("Content-Type") || blob.type || "application/pdf";
    return { blob, mimeType };
  },
};
