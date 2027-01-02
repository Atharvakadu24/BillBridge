"use client";

import React from "react";
import { RefreshCw, ShieldAlert, ShieldCheck } from "lucide-react";
import { useWorkspace } from "@/components/providers/WorkspaceProvider";
import { Button, Card, EmptyState } from "@/components/ui/primitives";

export function SessionGate({
  icon,
  unauthenticatedTitle,
  unauthenticatedDescription,
  children,
}: {
  icon?: React.ReactNode;
  unauthenticatedTitle: string;
  unauthenticatedDescription: string;
  children: React.ReactNode;
}) {
  const {
    authStatus,
    sessionError,
    activeOrgId,
    refreshOrganizations,
  } = useWorkspace();

  if (authStatus === "loading") {
    return (
      <Card className="p-8 text-center text-[13.5px] text-[#626962]">
        Validating session...
      </Card>
    );
  }

  if (authStatus === "offline") {
    return (
      <EmptyState
        icon={<ShieldAlert className="h-5 w-5 text-[#B76F0F]" />}
        title="BillBridge API is unavailable"
        description={
          sessionError ||
          "Unable to reach the backend server to verify your session."
        }
        action={
          <Button
            variant="secondary"
            onClick={() => void refreshOrganizations()}
          >
            <RefreshCw className="h-4 w-4" />
            Retry connection
          </Button>
        }
      />
    );
  }

  if (authStatus !== "authenticated") {
    return (
      <EmptyState
        icon={icon ?? <ShieldCheck className="h-5 w-5" />}
        title={unauthenticatedTitle}
        description={unauthenticatedDescription}
      />
    );
  }

  if (!activeOrgId) {
    return (
      <EmptyState
        icon={icon ?? <ShieldCheck className="h-5 w-5" />}
        title="No organization membership found"
        description="Your account is authenticated, but you do not currently belong to any organization."
      />
    );
  }

  return <>{children}</>;
}
