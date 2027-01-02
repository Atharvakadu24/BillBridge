"use client";

import React, { Suspense, useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  AlertTriangle,
  CheckCircle2,
  FileStack,
  RefreshCw,
  UploadCloud,
} from "lucide-react";
import { SessionGate } from "@/components/auth/SessionGate";
import { useWorkspace } from "@/components/providers/WorkspaceProvider";
import {
  Button,
  Card,
  EmptyState,
  Eyebrow,
  StatusPill,
} from "@/components/ui/primitives";
import { api, ApiError } from "@/lib/api/client";
import type { ClientResponse, DocumentUploadResponse } from "@/lib/api/types";
import { formatBytes, formatDateTime } from "@/lib/format";

const MAX_UPLOAD_SIZE_BYTES = 10_485_760; // 10 MiB default matching backend StorageSettings
const ALLOWED_MIME_TYPES = new Set([
  "application/pdf",
  "image/jpeg",
  "image/png",
]);
const ALLOWED_EXTENSIONS = [".pdf", ".jpg", ".jpeg", ".png"];

const PIPELINE_STAGES = [
  "queued",
  "preprocessing",
  "extraction",
  "grounding",
  "validation",
  "confidence",
  "completed",
] as const;

function createIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function validateUploadFile(candidate: File): string | null {
  if (candidate.size === 0) {
    return "Selected file is empty (0 bytes).";
  }
  if (candidate.size > MAX_UPLOAD_SIZE_BYTES) {
    return `File exceeds the ${formatBytes(MAX_UPLOAD_SIZE_BYTES)} maximum upload size.`;
  }
  const lowerName = candidate.name.toLowerCase();
  const hasAllowedExt = ALLOWED_EXTENSIONS.some((ext) =>
    lowerName.endsWith(ext)
  );
  const hasAllowedMime =
    candidate.type === "" || ALLOWED_MIME_TYPES.has(candidate.type);
  if (!hasAllowedExt || !hasAllowedMime) {
    return "Unsupported file type. Allowed formats: PDF, JPG, PNG.";
  }
  return null;
}

function DocumentsWorkspaceInner() {
  const searchParams = useSearchParams();
  const initialClientId = searchParams.get("client_id") ?? "";
  const { activeOrgId, activeOrg } = useWorkspace();

  const [clients, setClients] = useState<ClientResponse[]>([]);
  const [clientsLoading, setClientsLoading] = useState(false);
  const [clientsError, setClientsError] = useState<string | null>(null);
  const [selectedClientId, setSelectedClientId] = useState(initialClientId);

  const [file, setFile] = useState<File | null>(null);
  const [idempotencyKey, setIdempotencyKey] = useState<string>("");
  const [dragActive, setDragActive] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [uploads, setUploads] = useState<DocumentUploadResponse[]>([]);
  const requestSeq = useRef(0);

  const canUpload =
    activeOrg?.role === "owner" || activeOrg?.role === "accountant";

  const loadClients = useCallback(async () => {
    const seq = ++requestSeq.current;
    if (!activeOrgId) {
      setClients([]);
      setClientsLoading(false);
      setClientsError(null);
      return;
    }
    setClientsLoading(true);
    setClientsError(null);
    try {
      const res = await api.listClients(activeOrgId, {
        includeArchived: false,
        limit: 100,
      });
      if (seq !== requestSeq.current) return;
      setClients(res.clients);
      setSelectedClientId((prev) => {
        if (prev && res.clients.some((c) => c.id === prev)) return prev;
        return res.clients[0]?.id ?? "";
      });
    } catch (err) {
      if (seq !== requestSeq.current) return;
      setClients([]);
      setClientsError(
        err instanceof ApiError ? err.message : "Unable to load active clients."
      );
    } finally {
      if (seq === requestSeq.current) {
        setClientsLoading(false);
      }
    }
  }, [activeOrgId]);

  useEffect(() => {
    setUploads([]);
    setFile(null);
    setIdempotencyKey("");
    setError(null);
    setSelectedClientId(initialClientId);
    void loadClients();
  }, [loadClients, initialClientId]);

  const selectCandidateFile = (candidate: File | null) => {
    setError(null);
    if (!candidate) {
      setFile(null);
      setIdempotencyKey("");
      return;
    }
    const validationError = validateUploadFile(candidate);
    if (validationError) {
      setFile(null);
      setIdempotencyKey("");
      setError(validationError);
      return;
    }
    setFile(candidate);
    setIdempotencyKey(createIdempotencyKey());
  };

  const handleDrop = (e: React.DragEvent<HTMLLabelElement>) => {
    e.preventDefault();
    e.stopPropagation();
    setDragActive(false);
    const dropped = e.dataTransfer.files?.[0] ?? null;
    selectCandidateFile(dropped);
  };

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeOrgId || !selectedClientId || !file || uploading) return;

    const validationError = validateUploadFile(file);
    if (validationError) {
      setError(validationError);
      return;
    }

    const attemptKey = idempotencyKey || createIdempotencyKey();
    if (!idempotencyKey) {
      setIdempotencyKey(attemptKey);
    }

    setError(null);
    setUploading(true);
    try {
      const res = await api.uploadDocument(
        activeOrgId,
        selectedClientId,
        file,
        attemptKey
      );
      setUploads((prev) => [res, ...prev]);
      setFile(null);
      setIdempotencyKey("");
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
        // Rotate key on 4xx rejection/conflict so retry never collides with a poisoned key.
        if (err.status >= 400 && err.status < 500) {
          setIdempotencyKey(createIdempotencyKey());
        }
      } else {
        setError("Upload failed. Check that the BillBridge API is running.");
      }
    } finally {
      setUploading(false);
    }
  };

  return (
    <div className="mx-auto max-w-[1320px] px-5 py-7 sm:px-8">
      <div>
        <Eyebrow>Document Intake</Eyebrow>
        <h1 className="font-editorial mt-1 text-[34px] font-normal leading-tight text-[#161A17]">
          Documents
        </h1>
        <p className="mt-1 text-[13.5px] text-[#626962]">
          Upload PDF, JPG, or PNG supplier invoices for a client and enqueue
          them onto the PostgreSQL extraction pipeline.
        </p>
      </div>

      <div className="mt-6">
        <SessionGate
          icon={<FileStack className="h-5 w-5" />}
          unauthenticatedTitle="Sign in to upload documents"
          unauthenticatedDescription="Document uploads require an authenticated accountant or owner session and an active organization."
        >
          {clientsLoading ? (
            <Card className="p-8 text-center text-[13.5px] text-[#626962]">
              Loading active clients...
            </Card>
          ) : clientsError ? (
            <EmptyState
              icon={<AlertTriangle className="h-5 w-5 text-[#B76F0F]" />}
              title="Unable to load clients"
              description={clientsError}
              action={
                <Button variant="secondary" onClick={() => void loadClients()}>
                  <RefreshCw className="h-4 w-4" />
                  Retry
                </Button>
              }
            />
          ) : clients.length === 0 ? (
            <EmptyState
              icon={<FileStack className="h-5 w-5" />}
              title="Create a client before uploading documents"
              description="Every uploaded document is scoped to an active client inside your organization."
              action={
                <Link href="/clients">
                  <Button variant="primary">Go to Clients</Button>
                </Link>
              }
            />
          ) : (
            <div className="grid gap-6 lg:grid-cols-12">
              {/* Upload Form */}
              <Card className="p-5 lg:col-span-5">
                <Eyebrow>New Intake</Eyebrow>
                <h2 className="font-editorial mt-1 text-[22px] font-normal text-[#161A17]">
                  Upload invoice document
                </h2>

                <form
                  onSubmit={(e) => void handleUpload(e)}
                  className="mt-4 space-y-4"
                >
                  <div>
                    <label className="block text-[12px] font-medium text-[#434943]">
                      Client entity *
                    </label>
                    <select
                      aria-label="Client entity"
                      value={selectedClientId}
                      onChange={(e) => {
                        setSelectedClientId(e.target.value);
                        if (file) setIdempotencyKey(createIdempotencyKey());
                      }}
                      className="mt-1.5 h-9 w-full rounded-[8px] border border-[#E7E4DC] bg-[#FBF9F5] px-3 text-[13px] focus:border-[#0F5C48] focus:bg-white focus:outline-none"
                    >
                      {clients.map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.name} {c.gstin ? `(${c.gstin})` : ""}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div>
                    <label className="block text-[12px] font-medium text-[#434943]">
                      Invoice file (PDF, JPG, PNG · max 10 MB) *
                    </label>
                    <label
                      onDragOver={(e) => {
                        e.preventDefault();
                        setDragActive(true);
                      }}
                      onDragLeave={() => setDragActive(false)}
                      onDrop={handleDrop}
                      className={`mt-1.5 flex cursor-pointer flex-col items-center justify-center rounded-[10px] border border-dashed px-4 py-7 text-center bb-transition-panel ${
                        dragActive
                          ? "border-[#0F5C48] bg-[#EFF8F4]"
                          : "border-[#D5D0C4] bg-[#FBF9F5] hover:border-[#0F5C48] hover:bg-[#F5F2EA]"
                      }`}
                    >
                      <UploadCloud className="h-6 w-6 text-[#0F5C48]" />
                      <span className="mt-2 text-[13px] font-medium text-[#161A17]">
                        {file
                          ? file.name
                          : "Drop a PDF, JPG, or PNG here, or click to browse"}
                      </span>
                      <span className="mt-0.5 text-[11.5px] text-[#626962]">
                        {file
                          ? `${formatBytes(file.size)} · Ready to enqueue`
                          : "Server verifies magic bytes, SHA-256 deduplication, and size limits"}
                      </span>
                      <input
                        type="file"
                        accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png"
                        className="sr-only"
                        onChange={(e) =>
                          selectCandidateFile(e.target.files?.[0] ?? null)
                        }
                      />
                    </label>
                  </div>

                  {error && (
                    <div
                      role="alert"
                      className="rounded-[8px] border border-[#F1C5C2] bg-[#FDF3F2] px-3 py-2 text-[12.5px] text-[#C2362F]"
                    >
                      {error}
                    </div>
                  )}

                  <Button
                    type="submit"
                    variant="primary"
                    className="w-full"
                    disabled={!canUpload || !file || uploading}
                  >
                    {uploading
                      ? "Uploading & verifying file..."
                      : "Upload & Enqueue"}
                  </Button>
                  {!canUpload && (
                    <p className="text-[11.5px] text-[#626962]">
                      Viewer role cannot upload documents.
                    </p>
                  )}
                </form>
              </Card>

              {/* Current Session Submissions & Honest Backend Note */}
              <div className="space-y-4 lg:col-span-7">
                <Card className="p-5">
                  <Eyebrow>Pipeline Stages</Eyebrow>
                  <div className="mt-3 flex flex-wrap items-center gap-2">
                    {PIPELINE_STAGES.map((stage, idx) => (
                      <React.Fragment key={stage}>
                        <span className="rounded-full border border-[#E7E4DC] bg-[#FBF9F5] px-2.5 py-1 text-[11.5px] font-medium text-[#434943]">
                          {stage}
                        </span>
                        {idx < PIPELINE_STAGES.length - 1 && (
                          <span className="text-[11px] text-[#8AA69A]">→</span>
                        )}
                      </React.Fragment>
                    ))}
                  </div>
                  <p className="mt-3 text-[12.5px] leading-relaxed text-[#626962]">
                    Uploading enqueues a PostgreSQL extraction job; it does not
                    mean extraction has finished. Historical document listing,
                    live job-stage polling, and file-preview endpoints are not
                    yet exposed by the backend. Once processed, materialized
                    invoices appear in{" "}
                    <Link
                      href="/invoices"
                      className="font-medium text-[#0F5C48] hover:underline"
                    >
                      Invoices
                    </Link>
                    .
                  </p>
                </Card>

                {uploads.length === 0 ? (
                  <EmptyState
                    icon={<FileStack className="h-5 w-5" />}
                    title="No documents uploaded in this session"
                    description="Documents enqueued during this browser session will appear here with their document ID, job ID, and initial queue status."
                  />
                ) : (
                  <Card className="divide-y divide-[#E7E4DC] overflow-hidden">
                    <div className="bg-[#FBF9F5] px-4 py-2.5">
                      <Eyebrow>Current Session Submissions</Eyebrow>
                    </div>
                    {uploads.map((doc) => (
                      <div
                        key={doc.document_id}
                        className="flex flex-col justify-between gap-3 p-4 sm:flex-row sm:items-center"
                      >
                        <div>
                          <div className="flex flex-wrap items-center gap-2">
                            <CheckCircle2 className="h-4 w-4 text-[#187A56]" />
                            <span className="font-medium text-[#161A17]">
                              {doc.original_name}
                            </span>
                            <StatusPill
                              label={`Enqueued (${doc.job_status})`}
                              tone="warning"
                            />
                            {doc.idempotent_replay && (
                              <StatusPill
                                label="Idempotent replay"
                                tone="neutral"
                              />
                            )}
                          </div>
                          <div className="font-tabular mt-1 text-[11.5px] text-[#626962]">
                            Doc {doc.document_id.slice(0, 8)} · Job{" "}
                            {doc.job_id.slice(0, 8)} ·{" "}
                            {formatBytes(doc.size_bytes)} ·{" "}
                            {formatDateTime(doc.created_at)}
                          </div>
                        </div>
                        <div className="font-tabular text-[11px] text-[#626962]">
                          SHA-256: {doc.sha256.slice(0, 12)}…
                        </div>
                      </div>
                    ))}
                  </Card>
                )}
              </div>
            </div>
          )}
        </SessionGate>
      </div>
    </div>
  );
}

export default function DocumentsPage() {
  return (
    <Suspense
      fallback={
        <div className="mx-auto max-w-[1320px] px-5 py-7 text-[13.5px] text-[#626962] sm:px-8">
          Loading document workspace...
        </div>
      }
    >
      <DocumentsWorkspaceInner />
    </Suspense>
  );
}
