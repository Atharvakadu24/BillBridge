"use client";

import React, { useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Building2,
  ChevronLeft,
  ChevronRight,
  FileStack,
  FileText,
  LayoutDashboard,
  LogIn,
  LogOut,
  Menu,
  RefreshCw,
  X,
} from "lucide-react";
import { useWorkspace } from "@/components/providers/WorkspaceProvider";
import { Button, ConfirmDialog, StatusPill } from "@/components/ui/primitives";
import { ApiError } from "@/lib/api/client";

const NAV_ITEMS = [
  { href: "/", label: "Overview", icon: LayoutDashboard },
  { href: "/clients", label: "Clients", icon: Building2 },
  { href: "/invoices", label: "Invoices", icon: FileText },
  { href: "/documents", label: "Documents", icon: FileStack },
];

type AuthMode = "login" | "register";

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const {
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
  } = useWorkspace();

  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);

  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [authMode, setAuthMode] = useState<AuthMode>("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [organizationName, setOrganizationName] = useState("");
  const [authError, setAuthError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const [logoutOpen, setLogoutOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const [logoutError, setLogoutError] = useState<string | null>(null);

  const openAuthModal = (mode: AuthMode = "login") => {
    setAuthMode(mode);
    setAuthError(null);
    setPassword("");
    setConfirmPassword("");
    setAuthModalOpen(true);
  };

  const handleAuthSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting) return;
    setAuthError(null);

    const trimmedEmail = email.trim();
    if (!trimmedEmail || !trimmedEmail.includes("@")) {
      setAuthError("Enter a valid work email address.");
      return;
    }

    if (authMode === "register") {
      const trimmedOrg = organizationName.trim();
      if (!trimmedOrg) {
        setAuthError("Organization name is required.");
        return;
      }
      if (password.length < 8 || password.length > 128) {
        setAuthError("Password must be between 8 and 128 characters.");
        return;
      }
      if (!password.trim()) {
        setAuthError("Password cannot be whitespace-only.");
        return;
      }
      if (password !== confirmPassword) {
        setAuthError("Passwords do not match.");
        return;
      }
    } else if (!password) {
      setAuthError("Password is required.");
      return;
    }

    setSubmitting(true);
    try {
      if (authMode === "login") {
        await login(trimmedEmail, password);
      } else {
        await register({
          email: trimmedEmail,
          password,
          organization_name: organizationName.trim(),
          full_name: fullName.trim() || undefined,
        });
      }
      setAuthModalOpen(false);
      setPassword("");
      setConfirmPassword("");
    } catch (err) {
      if (err instanceof ApiError) {
        setAuthError(err.message);
      } else {
        setAuthError("Unable to reach the BillBridge API.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  const handleConfirmLogout = async () => {
    if (loggingOut) return;
    setLoggingOut(true);
    setLogoutError(null);
    try {
      await logout();
      setLogoutOpen(false);
    } catch (err) {
      if (err instanceof ApiError) {
        setLogoutError(err.message);
      } else {
        setLogoutError("Logout failed. Please retry while connected to the API.");
      }
    } finally {
      setLoggingOut(false);
    }
  };

  const sidebarContent = (isMobile = false) => {
    const isCompact = collapsed && !isMobile;
    return (
      <div className="flex h-full flex-col bg-[#0C291E] text-[#FBF9F5]">
        {/* Brand */}
        <div className="flex h-16 items-center justify-between border-b border-[#164432] px-4">
          <Link href="/" className="flex items-center gap-2.5 overflow-hidden">
            <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[7px] bg-[#C7F464] text-[13px] font-bold text-[#0C291E]">
              B
            </span>
            {!isCompact && (
              <span className="text-[16px] font-semibold tracking-tight text-[#FBF9F5]">
                BillBridge
              </span>
            )}
          </Link>
          {isMobile ? (
            <button
              type="button"
              onClick={() => setMobileOpen(false)}
              className="rounded-[6px] p-1.5 text-[#A7BDB3] hover:bg-[#164432] hover:text-white focus-visible:outline-2 focus-visible:outline-[#C7F464]"
              aria-label="Close navigation"
            >
              <X className="h-4 w-4" />
            </button>
          ) : (
            <button
              type="button"
              onClick={() => setCollapsed((c) => !c)}
              className="hidden rounded-[6px] p-1 text-[#A7BDB3] hover:bg-[#164432] hover:text-white focus-visible:outline-2 focus-visible:outline-[#C7F464] lg:inline-flex"
              aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            >
              {collapsed ? (
                <ChevronRight className="h-4 w-4" />
              ) : (
                <ChevronLeft className="h-4 w-4" />
              )}
            </button>
          )}
        </div>

        {/* Organization Switcher */}
        {!isCompact && (
          <div className="border-b border-[#164432] px-4 py-3">
            <div className="text-[10px] font-medium uppercase tracking-[0.09em] text-[#8AA69A]">
              Organization
            </div>
            {authStatus === "loading" ? (
              <div className="mt-1.5 text-[12px] text-[#A7BDB3]">
                Checking session...
              </div>
            ) : organizations.length > 1 ? (
              <select
                aria-label="Select active organization"
                value={activeOrgId ?? ""}
                onChange={(e) => setActiveOrgId(e.target.value)}
                className="mt-1.5 w-full rounded-[7px] border border-[#1E543E] bg-[#113527] px-2.5 py-1.5 text-[12.5px] font-medium text-[#FBF9F5] focus:outline-2 focus:outline-[#C7F464]"
              >
                {organizations.map((org) => (
                  <option
                    key={org.organization_id}
                    value={org.organization_id}
                  >
                    {org.organization_name} ({org.role})
                  </option>
                ))}
              </select>
            ) : organizations.length === 1 ? (
              <div className="mt-1.5 flex items-center justify-between gap-2 rounded-[7px] border border-[#1E543E] bg-[#113527] px-2.5 py-1.5 text-[12.5px]">
                <span className="truncate font-medium text-[#FBF9F5]">
                  {organizations[0].organization_name}
                </span>
                <span className="shrink-0 text-[11px] text-[#C7F464]">
                  {organizations[0].role}
                </span>
              </div>
            ) : authStatus === "offline" ? (
              <div className="mt-1.5 flex items-center justify-between gap-2 text-[12px] text-[#F2D7AE]">
                <span>API unavailable</span>
                <button
                  type="button"
                  onClick={() => void refreshOrganizations()}
                  className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-[#C7F464] hover:bg-[#164432]"
                >
                  <RefreshCw className="h-3 w-3" />
                  Retry
                </button>
              </div>
            ) : (
              <div className="mt-1 text-[12px] text-[#A7BDB3]">
                {authStatus === "authenticated"
                  ? "No organizations"
                  : "Not signed in"}
              </div>
            )}
          </div>
        )}

        {/* Navigation */}
        <nav className="flex-1 space-y-1 px-3 py-4" aria-label="Workspace">
          {!isCompact && (
            <div className="px-2 pb-1.5 text-[10px] font-medium uppercase tracking-[0.09em] text-[#8AA69A]">
              Workspace
            </div>
          )}
          {NAV_ITEMS.map((item) => {
            const active =
              item.href === "/"
                ? pathname === "/"
                : pathname.startsWith(item.href);
            const Icon = item.icon;
            return (
              <Link
                key={item.href}
                href={item.href}
                onClick={() => isMobile && setMobileOpen(false)}
                className={`flex items-center gap-3 rounded-[8px] px-2.5 py-2 text-[13.5px] font-medium bb-transition-panel focus-visible:outline-2 focus-visible:outline-[#C7F464] ${
                  active
                    ? "bg-[#164432] text-[#FBF9F5]"
                    : "text-[#B8CCC3] hover:bg-[#113527] hover:text-[#FBF9F5]"
                }`}
                title={isCompact ? item.label : undefined}
              >
                <Icon
                  className={`h-4 w-4 shrink-0 ${
                    active ? "text-[#C7F464]" : "text-[#8AA69A]"
                  }`}
                />
                {!isCompact && <span>{item.label}</span>}
              </Link>
            );
          })}
        </nav>

        {/* Session Footer */}
        <div className="border-t border-[#164432] p-3">
          {authStatus === "loading" ? (
            <div className="rounded-[8px] bg-[#113527] px-2.5 py-2 text-[12px] text-[#A7BDB3]">
              {!isCompact ? "Validating session..." : "…"}
            </div>
          ) : authStatus === "authenticated" ? (
            <div className="flex items-center justify-between gap-2 rounded-[8px] bg-[#113527] px-2.5 py-2">
              <div className="min-w-0">
                {!isCompact ? (
                  <>
                    <div className="truncate text-[12.5px] font-medium text-[#FBF9F5]">
                      {userName || userEmail || "Session active"}
                    </div>
                    <div className="truncate text-[11px] text-[#8AA69A]">
                      {activeOrg
                        ? `${activeOrg.organization_name} · ${activeOrg.role}`
                        : "Authenticated"}
                    </div>
                  </>
                ) : (
                  <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-[#C7F464] text-[11px] font-semibold text-[#0C291E]">
                    {(userName || userEmail || "U")[0].toUpperCase()}
                  </span>
                )}
              </div>
              {!isCompact && (
                <button
                  type="button"
                  onClick={() => {
                    setLogoutError(null);
                    setLogoutOpen(true);
                  }}
                  className="rounded-[6px] p-1.5 text-[#A7BDB3] hover:bg-[#164432] hover:text-white focus-visible:outline-2 focus-visible:outline-[#C7F464]"
                  title="Sign out"
                  aria-label="Sign out"
                >
                  <LogOut className="h-4 w-4" />
                </button>
              )}
            </div>
          ) : (
            <div className="space-y-1.5">
              <button
                type="button"
                onClick={() => openAuthModal("login")}
                className="flex w-full items-center justify-center gap-2 rounded-[8px] bg-[#C7F464] px-3 py-2 text-[13px] font-semibold text-[#0C291E] hover:bg-[#B5E64D] bb-transition-panel focus-visible:outline-2 focus-visible:outline-white"
              >
                <LogIn className="h-4 w-4 shrink-0" />
                {!isCompact && <span>Sign in</span>}
              </button>
              {!isCompact && (
                <button
                  type="button"
                  onClick={() => openAuthModal("register")}
                  className="w-full rounded-[8px] border border-[#1E543E] bg-[#113527] px-3 py-1.5 text-[12px] font-medium text-[#FBF9F5] hover:bg-[#164432] bb-transition-panel"
                >
                  Create account
                </button>
              )}
            </div>
          )}
        </div>
      </div>
    );
  };

  return (
    <div className="flex min-h-screen bg-[#FBF9F5] text-[#161A17]">
      {/* Desktop Sidebar */}
      <aside
        className={`hidden shrink-0 border-r border-[#164432] lg:block bb-transition-panel ${
          collapsed ? "w-[68px]" : "w-[228px]"
        }`}
      >
        <div className="sticky top-0 h-screen">{sidebarContent(false)}</div>
      </aside>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div
            className="fixed inset-0 bg-[#0C291E]/50"
            onClick={() => setMobileOpen(false)}
          />
          <div className="relative z-10 w-[260px] max-w-[85vw]">
            {sidebarContent(true)}
          </div>
        </div>
      )}

      {/* Main Content */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Top Mobile/Tablet Bar */}
        <header className="flex h-14 items-center justify-between border-b border-[#E7E4DC] bg-white px-4 lg:hidden">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              className="rounded-[6px] p-1.5 text-[#434943] hover:bg-[#F5F2EA]"
              aria-label="Open navigation"
            >
              <Menu className="h-5 w-5" />
            </button>
            <span className="font-semibold tracking-tight text-[#0C291E]">
              BillBridge
            </span>
          </div>
          {activeOrg ? (
            <StatusPill label={activeOrg.organization_name} tone="forest" />
          ) : authStatus === "loading" ? (
            <span className="text-[12px] text-[#626962]">Checking…</span>
          ) : (
            <Button
              size="sm"
              variant="accent"
              onClick={() => openAuthModal("login")}
            >
              Sign in
            </Button>
          )}
        </header>

        <main className="flex-1">{children}</main>
      </div>

      {/* Sign In / Register Modal */}
      {authModalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#0C291E]/50 p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="bb-auth-title"
        >
          <div className="bb-dialog-enter w-full max-w-md rounded-[12px] border border-[#E7E4DC] bg-white p-6 shadow-xl">
            <div className="flex items-start justify-between">
              <div>
                <h2
                  id="bb-auth-title"
                  className="font-editorial text-[24px] font-normal text-[#161A17]"
                >
                  {authMode === "login"
                    ? "Sign in to BillBridge"
                    : "Create your BillBridge workspace"}
                </h2>
                <p className="mt-1 text-[13px] text-[#626962]">
                  Uses HttpOnly session cookies and CSRF protection.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setAuthModalOpen(false)}
                className="rounded-[6px] p-1 text-[#626962] hover:bg-[#F5F2EA]"
                aria-label="Close authentication modal"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {/* Mode Switch */}
            <div className="mt-4 grid grid-cols-2 gap-1 rounded-[8px] border border-[#E7E4DC] bg-[#FBF9F5] p-1">
              <button
                type="button"
                onClick={() => {
                  setAuthMode("login");
                  setAuthError(null);
                }}
                className={`rounded-[6px] py-1.5 text-[12.5px] font-medium bb-transition-panel ${
                  authMode === "login"
                    ? "bg-[#0C291E] text-[#FBF9F5]"
                    : "text-[#434943] hover:text-[#161A17]"
                }`}
              >
                Sign in
              </button>
              <button
                type="button"
                onClick={() => {
                  setAuthMode("register");
                  setAuthError(null);
                }}
                className={`rounded-[6px] py-1.5 text-[12.5px] font-medium bb-transition-panel ${
                  authMode === "register"
                    ? "bg-[#0C291E] text-[#FBF9F5]"
                    : "text-[#434943] hover:text-[#161A17]"
                }`}
              >
                Create account
              </button>
            </div>

            <form
              onSubmit={(e) => void handleAuthSubmit(e)}
              className="mt-4 space-y-3.5"
              noValidate
            >
              {authMode === "register" && (
                <>
                  <div>
                    <label className="block text-[12px] font-medium text-[#434943]">
                      Full name (optional)
                    </label>
                    <input
                      type="text"
                      maxLength={255}
                      value={fullName}
                      onChange={(e) => setFullName(e.target.value)}
                      placeholder="Ananya Mehta"
                      className="mt-1 w-full rounded-[8px] border border-[#E7E4DC] bg-[#FBF9F5] px-3 py-2 text-[13.5px] focus:border-[#0F5C48] focus:bg-white focus:outline-none"
                    />
                  </div>
                  <div>
                    <label className="block text-[12px] font-medium text-[#434943]">
                      Organization name *
                    </label>
                    <input
                      type="text"
                      required
                      maxLength={255}
                      value={organizationName}
                      onChange={(e) => setOrganizationName(e.target.value)}
                      placeholder="Mehta & Co. Chartered Accountants"
                      className="mt-1 w-full rounded-[8px] border border-[#E7E4DC] bg-[#FBF9F5] px-3 py-2 text-[13.5px] focus:border-[#0F5C48] focus:bg-white focus:outline-none"
                    />
                  </div>
                </>
              )}

              <div>
                <label className="block text-[12px] font-medium text-[#434943]">
                  Work email *
                </label>
                <input
                  type="email"
                  required
                  maxLength={254}
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="accountant@company.in"
                  className="mt-1 w-full rounded-[8px] border border-[#E7E4DC] bg-[#FBF9F5] px-3 py-2 text-[13.5px] focus:border-[#0F5C48] focus:bg-white focus:outline-none"
                />
              </div>

              <div>
                <label className="block text-[12px] font-medium text-[#434943]">
                  Password *
                </label>
                <input
                  type="password"
                  required
                  maxLength={128}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder={
                    authMode === "register" ? "At least 8 characters" : ""
                  }
                  className="mt-1 w-full rounded-[8px] border border-[#E7E4DC] bg-[#FBF9F5] px-3 py-2 text-[13.5px] focus:border-[#0F5C48] focus:bg-white focus:outline-none"
                />
              </div>

              {authMode === "register" && (
                <div>
                  <label className="block text-[12px] font-medium text-[#434943]">
                    Confirm password *
                  </label>
                  <input
                    type="password"
                    required
                    maxLength={128}
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    className="mt-1 w-full rounded-[8px] border border-[#E7E4DC] bg-[#FBF9F5] px-3 py-2 text-[13.5px] focus:border-[#0F5C48] focus:bg-white focus:outline-none"
                  />
                </div>
              )}

              {authError && (
                <div
                  role="alert"
                  className="rounded-[8px] border border-[#F1C5C2] bg-[#FDF3F2] px-3 py-2 text-[12.5px] text-[#C2362F]"
                >
                  {authError}
                </div>
              )}

              <div className="flex justify-end gap-2 pt-1">
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => setAuthModalOpen(false)}
                  disabled={submitting}
                >
                  Cancel
                </Button>
                <Button type="submit" variant="primary" disabled={submitting}>
                  {submitting
                    ? authMode === "login"
                      ? "Signing in..."
                      : "Creating workspace..."
                    : authMode === "login"
                      ? "Sign in"
                      : "Create account"}
                </Button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Logout Confirmation Dialog */}
      <ConfirmDialog
        open={logoutOpen}
        title="Sign out of BillBridge?"
        description="Your current database session will be revoked and authentication cookies cleared."
        confirmLabel="Sign out"
        confirmVariant="danger"
        busy={loggingOut}
        onCancel={() => {
          setLogoutOpen(false);
          setLogoutError(null);
        }}
        onConfirm={() => void handleConfirmLogout()}
      >
        {logoutError && (
          <div
            role="alert"
            className="rounded-[8px] border border-[#F1C5C2] bg-[#FDF3F2] px-3 py-2 text-[12.5px] text-[#C2362F]"
          >
            {logoutError}
          </div>
        )}
      </ConfirmDialog>
    </div>
  );
}
