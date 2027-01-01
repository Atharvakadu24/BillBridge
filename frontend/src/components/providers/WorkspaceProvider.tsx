"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
} from "react";
import { api, ApiError } from "@/lib/api/client";
import type { OrganizationSummary } from "@/lib/api/types";

type AuthStatus = "loading" | "authenticated" | "unauthenticated" | "offline";

interface WorkspaceContextValue {
  authStatus: AuthStatus;
  organizations: OrganizationSummary[];
  activeOrg: OrganizationSummary | null;
  activeOrgId: string | null;
  setActiveOrgId: (orgId: string) => void;
  userEmail: string | null;
  userName: string | null;
  login: (email: string, password: string) => Promise<void>;
  register: (payload: {
    email: string;
    password: string;
    organization_name: string;
    full_name?: string;
  }) => Promise<void>;
  logout: () => Promise<void>;
  refreshOrganizations: () => Promise<void>;
}

const WorkspaceContext = createContext<WorkspaceContextValue | null>(null);

const ORG_STORAGE_KEY = "billbridge_active_org_id";

export function WorkspaceProvider({ children }: { children: React.ReactNode }) {
  const [authStatus, setAuthStatus] = useState<AuthStatus>("loading");
  const [organizations, setOrganizations] = useState<OrganizationSummary[]>([]);
  const [activeOrgId, setActiveOrgIdState] = useState<string | null>(null);
  const [userEmail, setUserEmail] = useState<string | null>(null);
  const [userName, setUserName] = useState<string | null>(null);

  const refreshOrganizations = useCallback(async () => {
    try {
      const res = await api.listOrganizations();
      setOrganizations(res.organizations);
      setAuthStatus("authenticated");

      const stored =
        typeof window !== "undefined"
          ? window.localStorage.getItem(ORG_STORAGE_KEY)
          : null;
      const validStored = res.organizations.find(
        (org) => org.organization_id === stored
      );
      const nextOrgId =
        validStored?.organization_id ??
        res.organizations[0]?.organization_id ??
        null;
      setActiveOrgIdState(nextOrgId);
      if (nextOrgId && typeof window !== "undefined") {
        window.localStorage.setItem(ORG_STORAGE_KEY, nextOrgId);
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setOrganizations([]);
        setActiveOrgIdState(null);
        setAuthStatus("unauthenticated");
      } else {
        setOrganizations([]);
        setActiveOrgIdState(null);
        setAuthStatus("offline");
      }
    }
  }, []);

  useEffect(() => {
    void refreshOrganizations();
  }, [refreshOrganizations]);

  const setActiveOrgId = useCallback((orgId: string) => {
    setActiveOrgIdState(orgId);
    if (typeof window !== "undefined") {
      window.localStorage.setItem(ORG_STORAGE_KEY, orgId);
    }
  }, []);

  const login = useCallback(
    async (email: string, password: string) => {
      const res = await api.login(email, password);
      setUserEmail(res.email);
      setUserName(res.full_name);
      await refreshOrganizations();
    },
    [refreshOrganizations]
  );

  const register = useCallback(
    async (payload: {
      email: string;
      password: string;
      organization_name: string;
      full_name?: string;
    }) => {
      const res = await api.register(payload);
      setUserEmail(res.email);
      setUserName(res.full_name);
      await api.login(payload.email, payload.password);
      await refreshOrganizations();
    },
    [refreshOrganizations]
  );

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } finally {
      setOrganizations([]);
      setActiveOrgIdState(null);
      setUserEmail(null);
      setUserName(null);
      setAuthStatus("unauthenticated");
    }
  }, []);

  const activeOrg =
    organizations.find((o) => o.organization_id === activeOrgId) ?? null;

  return (
    <WorkspaceContext.Provider
      value={{
        authStatus,
        organizations,
        activeOrg,
        activeOrgId,
        setActiveOrgId,
        userEmail,
        userName,
        login,
        register,
        logout,
        refreshOrganizations,
      }}
    >
      {children}
    </WorkspaceContext.Provider>
  );
}

export function useWorkspace() {
  const ctx = useContext(WorkspaceContext);
  if (!ctx) {
    throw new Error("useWorkspace must be used inside WorkspaceProvider");
  }
  return ctx;
}
