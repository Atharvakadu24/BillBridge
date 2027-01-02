"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import { api, ApiError, setUnauthorizedHandler } from "@/lib/api/client";
import type { OrganizationSummary } from "@/lib/api/types";

export type AuthStatus =
  | "loading"
  | "authenticated"
  | "unauthenticated"
  | "offline";

interface WorkspaceContextValue {
  authStatus: AuthStatus;
  sessionError: string | null;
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

function clearStoredOrgId() {
  if (typeof window !== "undefined") {
    window.localStorage.removeItem(ORG_STORAGE_KEY);
  }
}

export function WorkspaceProvider({ children }: { children: React.ReactNode }) {
  const [authStatus, setAuthStatus] = useState<AuthStatus>("loading");
  const [sessionError, setSessionError] = useState<string | null>(null);
  const [organizations, setOrganizations] = useState<OrganizationSummary[]>([]);
  const [activeOrgId, setActiveOrgIdState] = useState<string | null>(null);
  const [userEmail, setUserEmail] = useState<string | null>(null);
  const [userName, setUserName] = useState<string | null>(null);
  const inFlightRefresh = useRef<Promise<void> | null>(null);

  const clearSessionState = useCallback((nextStatus: AuthStatus, errorMsg: string | null = null) => {
    setOrganizations([]);
    setActiveOrgIdState(null);
    setUserEmail(null);
    setUserName(null);
    setSessionError(errorMsg);
    setAuthStatus(nextStatus);
    if (nextStatus === "unauthenticated") {
      clearStoredOrgId();
    }
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      clearSessionState("unauthenticated");
    });
    return () => {
      setUnauthorizedHandler(null);
    };
  }, [clearSessionState]);

  const refreshOrganizations = useCallback(async () => {
    if (inFlightRefresh.current) {
      return inFlightRefresh.current;
    }

    const promise = (async () => {
      try {
        const res = await api.listOrganizations();
        setOrganizations(res.organizations);
        setSessionError(null);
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

        if (typeof window !== "undefined") {
          if (nextOrgId) {
            window.localStorage.setItem(ORG_STORAGE_KEY, nextOrgId);
          } else {
            window.localStorage.removeItem(ORG_STORAGE_KEY);
          }
        }
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          clearSessionState("unauthenticated");
        } else if (err instanceof ApiError) {
          clearSessionState("offline", err.message);
        } else {
          clearSessionState(
            "offline",
            "Unable to reach the BillBridge API."
          );
        }
      } finally {
        inFlightRefresh.current = null;
      }
    })();

    inFlightRefresh.current = promise;
    return promise;
  }, [clearSessionState]);

  useEffect(() => {
    void refreshOrganizations();
  }, [refreshOrganizations]);

  const setActiveOrgId = useCallback(
    (orgId: string) => {
      const valid = organizations.some((org) => org.organization_id === orgId);
      if (!valid) return;
      setActiveOrgIdState(orgId);
      if (typeof window !== "undefined") {
        window.localStorage.setItem(ORG_STORAGE_KEY, orgId);
      }
    },
    [organizations]
  );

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
      if (typeof window !== "undefined") {
        window.localStorage.setItem(ORG_STORAGE_KEY, res.organization_id);
      }
      await api.login(payload.email, payload.password);
      await refreshOrganizations();
    },
    [refreshOrganizations]
  );

  const logout = useCallback(async () => {
    try {
      await api.logout();
      clearSessionState("unauthenticated");
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        clearSessionState("unauthenticated");
        return;
      }
      throw err;
    }
  }, [clearSessionState]);

  const activeOrg =
    organizations.find((o) => o.organization_id === activeOrgId) ?? null;

  return (
    <WorkspaceContext.Provider
      value={{
        authStatus,
        sessionError,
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
