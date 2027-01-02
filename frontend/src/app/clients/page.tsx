"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { Building2, Plus, Search, X } from "lucide-react";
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

export default function ClientsPage() {
  const { activeOrgId, activeOrg } = useWorkspace();
  const [clients, setClients] = useState<ClientResponse[]>([]);
  const [includeArchived, setIncludeArchived] = useState(false);
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(false);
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
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const res = await api.listClients(activeOrgId, {
        includeArchived,
        limit: 100,
      });
      if (seq !== requestSeq.current) return;
      setClients(res.clients);
    } catch {
      if (seq !== requestSeq.current) return;
      setClients([]);
    } finally {
      if (seq === requestSeq.current) {
        setLoading(false);
      }
    }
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

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeOrgId) return;
    setCreateError(null);
    setCreating(true);
    try {
      await api.createClient(activeOrgId, {
        name: name.trim(),
        gstin: gstin.trim() || null,
        state_code: stateCode.trim() || null,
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
          <Button variant="primary" onClick={() => setCreateOpen(true)}>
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
            placeholder="Search client name or GSTIN..."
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
          ) : filtered.length === 0 ? (
          <EmptyState
            icon={<Building2 className="h-5 w-5" />}
            title={
              search
                ? "No matching clients"
                : "No clients registered in this organization"
            }
            description={
              search
                ? "Try clearing your search query or toggling archived clients."
                : "Add your first GST entity to begin uploading documents and reviewing invoices."
            }
            action={
              !search && canWrite ? (
                <Button variant="primary" onClick={() => setCreateOpen(true)}>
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
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <form
              onSubmit={(e) => void handleCreate(e)}
              className="mt-5 space-y-4"
            >
              <div>
                <label className="block text-[12px] font-medium text-[#434943]">
                  Client legal name *
                </label>
                <input
                  type="text"
                  required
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
                    onChange={(e) => setStateCode(e.target.value)}
                    placeholder="29"
                    className="font-tabular mt-1.5 w-full rounded-[8px] border border-[#E7E4DC] bg-[#FBF9F5] px-3 py-2 text-[13px] focus:border-[#0F5C48] focus:bg-white focus:outline-none"
                  />
                </div>
              </div>

              {createError && (
                <div className="rounded-[8px] border border-[#F1C5C2] bg-[#FDF3F2] px-3 py-2 text-[12.5px] text-[#C2362F]">
                  {createError}
                </div>
              )}

              <div className="flex justify-end gap-2 pt-1">
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => setCreateOpen(false)}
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
