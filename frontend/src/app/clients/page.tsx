"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  Building2,
  ChevronLeft,
  ChevronRight,
  Plus,
  RefreshCw,
  Search,
  X,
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
import type { ClientResponse } from "@/lib/api/types";
import { formatShortDate } from "@/lib/format";

const PAGE_SIZE = 25;

export default function ClientsPage() {
  const { activeOrgId, activeOrg } = useWorkspace();
  const [clients, setClients] = useState<ClientResponse[]>([]);
  const [includeArchived, setIncludeArchived] = useState(false);
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const requestSeq = useRef(0);

  const [createOpen, setCreateOpen] = useState(false);
  const [name, setName] = useState("");
  const [gstin, setGstin] = useState("");
  const [stateCode, setStateCode] = useState("");
  const [createError, setCreateError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const canWrite =
    activeOrg?.role === "owner" || activeOrg?.role === "accountant";

  const loadClients = useCallback(async () => {
    const seq = ++requestSeq.current;
    if (!activeOrgId) {
      setClients([]);
      setLoadError(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    setLoadError(null);
    try {
      const res = await api.listClients(activeOrgId, {
        includeArchived,
        limit: PAGE_SIZE,
        offset,
      });
      if (seq !== requestSeq.current) return;
      setClients(res.clients);
    } catch (err) {
      if (seq !== requestSeq.current) return;
      setClients([]);
      setLoadError(
        err instanceof ApiError ? err.message : "Unable to load clients."
      );
    } finally {
      if (seq === requestSeq.current) {
        setLoading(false);
      }
    }
  }, [activeOrgId, includeArchived, offset]);

  useEffect(() => {
    setOffset(0);
  }, [activeOrgId, includeArchived]);

  useEffect(() => {
    setClients([]);
    void loadClients();
  }, [loadClients]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return clients;
    return clients.filter(
      (c) =>
        c.name.toLowerCase().includes(q) ||
        (c.gstin ?? "").toLowerCase().includes(q)
    );
  }, [clients, search]);

  const hasNextPage = clients.length === PAGE_SIZE;
  const hasPrevPage = offset > 0;

  const openCreateModal = () => {
    setCreateError(null);
    setCreateOpen(true);
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeOrgId || creating) return;
    setCreateError(null);

    const normalizedName = name.trim().replace(/\s+/g, " ");
    const normalizedGstin = gstin.trim().toUpperCase();
    const normalizedState = stateCode.trim().toUpperCase();

    if (!normalizedName) {
      setCreateError("Client legal name is required.");
      return;
    }
    if (normalizedGstin && normalizedGstin.length > 15) {
      setCreateError("GSTIN must be at most 15 characters.");
      return;
    }
    if (normalizedState && normalizedState.length !== 2) {
      setCreateError("State code must be exactly 2 characters (e.g. 29).");
      return;
    }

    setCreating(true);
    try {
      await api.createClient(activeOrgId, {
        name: normalizedName,
        gstin: normalizedGstin || null,
        state_code: normalizedState || null,
      });
      setCreateOpen(false);
      setName("");
      setGstin("");
      setStateCode("");
      await loadClients();
    } catch (err) {
      if (err instanceof ApiError) {
        setCreateError(err.message);
      } else {
        setCreateError("Failed to create client.");
      }
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="mx-auto max-w-[1320px] px-5 py-7 sm:px-8">
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-end">
        <div>
          <Eyebrow>Client Directory</Eyebrow>
          <h1 className="font-editorial mt-1 text-[34px] font-normal leading-tight text-[#161A17]">
            Clients
          </h1>
          <p className="mt-1 text-[13.5px] text-[#626962]">
            Organization-scoped GST entities, state codes, and accounting
            ledger mappings.
          </p>
        </div>
        {canWrite && (
          <Button variant="primary" onClick={openCreateModal}>
            <Plus className="h-4 w-4" />
            Add client
          </Button>
        )}
      </div>

      {/* Filter Bar */}
      <Card className="mt-6 flex flex-col gap-3 p-3.5 sm:flex-row sm:items-center sm:justify-between">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-[#626962]" />
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Filter loaded clients by name or GSTIN..."
            className="h-9 w-full rounded-[8px] border border-[#E7E4DC] bg-[#FBF9F5] pr-3 pl-9 text-[13px] focus:border-[#0F5C48] focus:bg-white focus:outline-none"
          />
        </div>
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant={!includeArchived ? "primary" : "secondary"}
            onClick={() => setIncludeArchived(false)}
          >
            Active only
          </Button>
          <Button
            size="sm"
            variant={includeArchived ? "primary" : "secondary"}
            onClick={() => setIncludeArchived(true)}
          >
            Include archived
          </Button>
        </div>
      </Card>

      <div className="mt-5">
        <SessionGate
          icon={<Building2 className="h-5 w-5" />}
          unauthenticatedTitle="Sign in to view organization clients"
          unauthenticatedDescription="Client records are strictly isolated per organization via PostgreSQL Row-Level Security."
        >
          {loading ? (
            <Card className="p-8 text-center text-[13.5px] text-[#626962]">
              Loading clients...
            </Card>
          ) : loadError ? (
            <EmptyState
              icon={<AlertTriangle className="h-5 w-5 text-[#B76F0F]" />}
              title="Unable to load clients"
              description={loadError}
              action={
                <Button variant="secondary" onClick={() => void loadClients()}>
                  <RefreshCw className="h-4 w-4" />
                  Retry
                </Button>
              }
            />
          ) : filtered.length === 0 ? (
            <EmptyState
              icon={<Building2 className="h-5 w-5" />}
              title={
                search
                  ? "No matching clients on this page"
                  : includeArchived
                    ? "No clients found in this organization"
                    : "No active clients in this organization"
              }
              description={
                search
                  ? "Try clearing your search query or navigating pages."
                  : "Add your first GST entity to begin uploading documents and reviewing invoices."
              }
              action={
                !search && canWrite ? (
                  <Button variant="primary" onClick={openCreateModal}>
                    <Plus className="h-4 w-4" />
                    Add first client
                  </Button>
                ) : undefined
              }
            />
          ) : (
            <Card className="overflow-hidden">
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left text-[13px]">
                  <thead>
                    <tr className="border-b border-[#E7E4DC] bg-[#FBF9F5] text-[11px] font-medium uppercase tracking-[0.06em] text-[#626962]">
                      <th className="px-4 py-3">Client Name</th>
                      <th className="px-4 py-3">GSTIN</th>
                      <th className="px-4 py-3">State Code</th>
                      <th className="px-4 py-3">Created</th>
                      <th className="px-4 py-3 text-right">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#E7E4DC]">
                    {filtered.map((client) => (
                      <tr
                        key={client.id}
                        className="hover:bg-[#FBF9F5] bb-transition-panel"
                      >
                        <td className="px-4 py-3.5 font-medium text-[#161A17]">
                          <Link
                            href={`/clients/${client.id}`}
                            className="text-[#0F5C48] hover:underline"
                          >
                            {client.name}
                          </Link>
                        </td>
                        <td className="font-tabular px-4 py-3.5 text-[#434943]">
                          {client.gstin || "—"}
                        </td>
                        <td className="font-tabular px-4 py-3.5 text-[#434943]">
                          {client.state_code || "—"}
                        </td>
                        <td className="font-tabular px-4 py-3.5 text-[#626962]">
                          {formatShortDate(client.created_at)}
                        </td>
                        <td className="px-4 py-3.5 text-right">
                          <StatusPill
                            label={client.archived_at ? "Archived" : "Active"}
                            tone={client.archived_at ? "neutral" : "success"}
                          />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {(hasPrevPage || hasNextPage) && (
                <div className="flex items-center justify-between border-t border-[#E7E4DC] bg-[#FBF9F5] px-4 py-2.5 text-[12.5px] text-[#626962]">
                  <span className="font-tabular">
                    Showing {offset + 1}–{offset + clients.length}
                  </span>
                  <div className="flex items-center gap-2">
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={!hasPrevPage}
                      onClick={() =>
                        setOffset((prev) => Math.max(0, prev - PAGE_SIZE))
                      }
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                      Previous
                    </Button>
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={!hasNextPage}
                      onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
                    >
                      Next
                      <ChevronRight className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
              )}
            </Card>
          )}
        </SessionGate>
      </div>

      {/* Add Client Modal */}
      {createOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#0C291E]/45 p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="bb-add-client-title"
        >
          <div className="bb-dialog-enter w-full max-w-md rounded-[12px] border border-[#E7E4DC] bg-white p-6 shadow-xl">
            <div className="flex items-start justify-between">
              <div>
                <h2
                  id="bb-add-client-title"
                  className="font-editorial text-[24px] font-normal text-[#161A17]"
                >
                  Add client
                </h2>
                <p className="mt-1 text-[13px] text-[#626962]">
                  Register a client entity inside {activeOrg?.organization_name}.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setCreateOpen(false)}
                className="rounded-[6px] p-1 text-[#626962] hover:bg-[#F5F2EA]"
                aria-label="Close add client modal"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <form
              onSubmit={(e) => void handleCreate(e)}
              className="mt-5 space-y-4"
              noValidate
            >
              <div>
                <label className="block text-[12px] font-medium text-[#434943]">
                  Client legal name *
                </label>
                <input
                  type="text"
                  required
                  maxLength={255}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Meridian Retail Pvt. Ltd."
                  className="mt-1.5 w-full rounded-[8px] border border-[#E7E4DC] bg-[#FBF9F5] px-3 py-2 text-[13.5px] focus:border-[#0F5C48] focus:bg-white focus:outline-none"
                />
              </div>
              <div className="grid grid-cols-3 gap-3">
                <div className="col-span-2">
                  <label className="block text-[12px] font-medium text-[#434943]">
                    GSTIN (optional)
                  </label>
                  <input
                    type="text"
                    maxLength={15}
                    value={gstin}
                    onChange={(e) => setGstin(e.target.value.toUpperCase())}
                    placeholder="29AAACM1122K1Z5"
                    className="font-tabular mt-1.5 w-full rounded-[8px] border border-[#E7E4DC] bg-[#FBF9F5] px-3 py-2 text-[13px] focus:border-[#0F5C48] focus:bg-white focus:outline-none"
                  />
                </div>
                <div>
                  <label className="block text-[12px] font-medium text-[#434943]">
                    State code
                  </label>
                  <input
                    type="text"
                    maxLength={2}
                    value={stateCode}
                    onChange={(e) => setStateCode(e.target.value.toUpperCase())}
                    placeholder="29"
                    className="font-tabular mt-1.5 w-full rounded-[8px] border border-[#E7E4DC] bg-[#FBF9F5] px-3 py-2 text-[13px] focus:border-[#0F5C48] focus:bg-white focus:outline-none"
                  />
                </div>
              </div>

              {createError && (
                <div
                  role="alert"
                  className="rounded-[8px] border border-[#F1C5C2] bg-[#FDF3F2] px-3 py-2 text-[12.5px] text-[#C2362F]"
                >
                  {createError}
                </div>
              )}

              <div className="flex justify-end gap-2 pt-1">
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => setCreateOpen(false)}
                  disabled={creating}
                >
                  Cancel
                </Button>
                <Button type="submit" variant="primary" disabled={creating}>
                  {creating ? "Creating..." : "Create client"}
                </Button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
