"use client";

import React, { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { CheckCircle2, FileStack, UploadCloud } from "lucide-react";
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

const PIPELINE_STAGES = [
  "queued",
  "preprocessing",
  "extraction",
  "grounding",
  "validation",
  "confidence",
  "completed",
] as const;

function DocumentsWorkspaceInner() {
  const searchParams = useSearchParams();
  const initialClientId = searchParams.get("client_id") ?? "";
  const { activeOrgId, activeOrg } = useWorkspace();

  const [clients, setClients] = useState<ClientResponse[]>([]);
  const [selectedClientId, setSelectedClientId] = useState(initialClientId);
  const [file, setFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [uploads, setUploads] = useState<DocumentUploadResponse[]>([]);

  const canUpload =
    activeOrg?.role === "owner" || activeOrg?.role === "accountant";

  useEffect(() => {
    setUploads([]);
    setFile(null);
    setError(null);
    setSelectedClientId(initialClientId);
    if (!activeOrgId) {
      setClients([]);
      return;
    }
    let cancelled = false;
    api
      .listClients(activeOrgId, { includeArchived: false, limit: 100 })
      .then((res) => {
        if (cancelled) return;
        setClients(res.clients);
        setSelectedClientId((prev) => {
          if (prev && res.clients.some((c) => c.id === prev)) return prev;
          return res.clients[0]?.id ?? "";
        });
      })
      .catch(() => {
        if (cancelled) return;
        setClients([]);
      });
    return () => {
      cancelled = true;
    };
  }, [activeOrgId, initialClientId]);

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeOrgId || !selectedClientId || !file) return;
    setError(null);
    setUploading(true);
    try {
      const idempotencyKey =
        typeof crypto !== "undefined" && "randomUUID" in crypto
          ? crypto.randomUUID()
          : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
      const res = await api.uploadDocument(
        activeOrgId,
        selectedClientId,
        file,
        idempotencyKey
      );
      setUploads((prev) => [res, ...prev]);
      setFile(null);
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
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
          {clients.length === 0 ? (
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
                  value={selectedClientId}
                  onChange={(e) => setSelectedClientId(e.target.value)}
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
                  Invoice file (PDF, JPG, PNG) *
                </label>
                <label className="mt-1.5 flex cursor-pointer flex-col items-center justify-center rounded-[10px] border border-dashed border-[#D5D0C4] bg-[#FBF9F5] px-4 py-7 text-center hover:border-[#0F5C48] hover:bg-[#F5F2EA] bb-transition-panel">
                  <UploadCloud className="h-6 w-6 text-[#0F5C48]" />
                  <span className="mt-2 text-[13px] font-medium text-[#161A17]">
                    {file ? file.name : "Choose a PDF, JPG, or PNG file"}
                  </span>
                  <span className="mt-0.5 text-[11.5px] text-[#626962]">
                    {file
                      ? formatBytes(file.size)
                      : "Server verifies magic bytes, SHA-256 deduplication, and size limits"}
                  </span>
                  <input
                    type="file"
                    accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png"
                    className="sr-only"
                    onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                  />
                </label>
              </div>

              {error && (
                <div className="rounded-[8px] border border-[#F1C5C2] bg-[#FDF3F2] px-3 py-2 text-[12.5px] text-[#C2362F]">
                  {error}
                </div>
              )}

              <Button
                type="submit"
                variant="primary"
                className="w-full"
                disabled={!canUpload || !file || uploading}
              >
                {uploading ? "Uploading & Enqueuing..." : "Upload & Enqueue"}
              </Button>
              {!canUpload && (
                <p className="text-[11.5px] text-[#626962]">
                  Viewer role cannot upload documents.
                </p>
              )}
            </form>
          </Card>

          {/* Session Uploads & Pipeline Reference */}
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
                Once the background worker completes{" "}
                <code className="font-mono text-[11.5px]">confidence</code>, the
                materialized invoice appears in{" "}
                <Link
                  href="/invoices"
                  className="font-medium text-[#0F5C48] hover:underline"
                >
                  Invoices
                </Link>
                . Historical document listing and raw file-stream endpoints are
                not yet exposed by the backend API.
              </p>
            </Card>

            {uploads.length === 0 ? (
              <EmptyState
                icon={<FileStack className="h-5 w-5" />}
                title="No documents uploaded in this session"
                description="Uploaded documents and their PostgreSQL extraction job IDs will appear here immediately after submission."
              />
            ) : (
              <Card className="divide-y divide-[#E7E4DC] overflow-hidden">
                {uploads.map((doc) => (
                  <div
                    key={doc.document_id}
                    className="flex flex-col justify-between gap-3 p-4 sm:flex-row sm:items-center"
                  >
                    <div>
                      <div className="flex items-center gap-2">
                        <CheckCircle2 className="h-4 w-4 text-[#187A56]" />
                        <span className="font-medium text-[#161A17]">
                          {doc.original_name}
                        </span>
                        <StatusPill label={doc.job_status} tone="warning" />
                        {doc.idempotent_replay && (
                          <StatusPill label="Idempotent replay" tone="neutral" />
                        )}
                      </div>
                      <div className="font-tabular mt-1 text-[11.5px] text-[#626962]">
                        Doc {doc.document_id.slice(0, 8)} · Job{" "}
                        {doc.job_id.slice(0, 8)} · {formatBytes(doc.size_bytes)}{" "}
                        · {formatDateTime(doc.created_at)}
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
