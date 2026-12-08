import React from "react";
import { ShieldAlert } from "lucide-react";
import { useAuth } from "../app/auth";
import type { UserRole } from "../api/types";

interface RoleGuardProps {
  allowedRoles: UserRole[];
  children: React.ReactNode;
}

export function RoleGuard({ allowedRoles, children }: RoleGuardProps) {
  const { user } = useAuth();

  if (!user || !allowedRoles.includes(user.role)) {
    return (
      <div className="rounded-xl border border-rose-800/70 bg-rose-950/30 p-6 text-rose-100">
        <div className="flex items-start gap-3">
          <ShieldAlert className="mt-0.5 h-6 w-6 shrink-0 text-rose-400" />
          <div>
            <h2 className="text-base font-semibold text-rose-200">
              Access Restricted (403 — Role Guard)
            </h2>
            <p className="mt-1 text-sm text-rose-200/80">
              Current role <span className="font-mono font-semibold">{user?.role ?? "anonymous"}</span>{" "}
              is not permitted to access this view. Allowed roles:{" "}
              <span className="font-mono">{allowedRoles.join(", ")}</span>.
            </p>
          </div>
        </div>
      </div>
    );
  }

  return <>{children}</>;
}
