import { type ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { useAuthStore } from "@/features/auth/store/authStore";

/**
 * Batch C (P0 role-permission fix) — frontend permission checks.
 *
 * The backend is the only gate. These helpers decide what the UI *shows*;
 * they never grant access on their own:
 *
 * - No `user_type` bypass: `admin`, `superadmin` (or `super_admin`) and
 *   `teacher` grant nothing. A user can only see a page/action when the
 *   server-issued semantic permission keys (`user.permissions`, as returned
 *   by `GET /auth/me/` through the Batch C registry) contain the key.
 * - No `"*"` wildcard grant: `"*"` is a superuser bootstrap/recovery signal
 *   from the server, not a semantic permission key, so it grants nothing
 *   here. A superuser therefore needs the semantic keys in `permissions`
 *   (see the Batch C MeView change) to see perm-gated pages in the UI.
 * - No teacher hardcoded list: teachers get their grants from the server
 *   like everyone else.
 * - While permissions are still loading (`user.permissions === undefined`),
 *   access is DENIED — never passed through. `ProtectedRoute` renders a
 *   loading spinner in that state instead of the page or a redirect.
 *
 * `user_type` is still normalised to a single `superadmin` spelling, but
 * only for display / landing decisions elsewhere — never as a grant.
 */

export type PermissionStatus = "loading" | "allowed" | "denied";

/** Single spelling for `user_type` — display / landing only, never a grant. */
export function normalizeUserType(userType: string | undefined | null): string | undefined {
  if (!userType) return undefined;
  const normalized = userType.toLowerCase();
  return normalized === "super_admin" ? "superadmin" : normalized;
}

/**
 * Semantic view keys of the modules whose content the dashboard
 * (`DashboardHomePage`, rendered at `/` and at `/system`) surfaces:
 * students + staff KPIs, attendance, classes/sections structure, upcoming
 * exams, the fees module card, and devices/system health. `/system` is
 * reachable when the user holds at least one of these keys. The `/` route
 * itself stays auth-only (landing page); `/system` is the stricter alias.
 */
export const DASHBOARD_MODULE_VIEW_PERMISSIONS: readonly string[] = [
  "students.view",
  "staff.view",
  "attendance.view",
  "academics.view",
  "exams.view",
  "fees.view",
  "devices.view",
];

export function usePermissions(): string[] {
  const user = useAuthStore((s) => s.user);
  return user?.permissions ?? [];
}

/**
 * Three-state permission check. `loading` means the server has not supplied
 * a permission list yet (`permissions === undefined`, or the session is
 * still restoring) — callers must treat it as "deny, show loading", never
 * as a pass.
 */
export function usePermissionStatus(perm?: string): PermissionStatus {
  const user = useAuthStore((s) => s.user);
  const isRestoring = useAuthStore((s) => s.isRestoring);
  // No key required: auth-only surface (e.g. `/`, `/profile`).
  if (!perm) return "allowed";
  if (!user) return "denied";
  if (isRestoring || user.permissions === undefined) return "loading";
  return user.permissions.includes(perm) ? "allowed" : "denied";
}

/** Boolean form of `usePermissionStatus`: allowed only, loading denies. */
export function usePermission(perm?: string): boolean {
  return usePermissionStatus(perm) === "allowed";
}

/** Allowed when the user holds at least one of `perms`; loading denies. */
export function usePermissionAnyStatus(perms?: readonly string[]): PermissionStatus {
  const user = useAuthStore((s) => s.user);
  const isRestoring = useAuthStore((s) => s.isRestoring);
  if (!perms || perms.length === 0) return "allowed";
  if (!user) return "denied";
  if (isRestoring || user.permissions === undefined) return "loading";
  return perms.some((perm) => user.permissions?.includes(perm)) ? "allowed" : "denied";
}

/** Boolean form of `usePermissionAnyStatus`: allowed only, loading denies. */
export function usePermissionAny(perms?: readonly string[]): boolean {
  return usePermissionAnyStatus(perms) === "allowed";
}

interface CanProps {
  perm?: string;
  /** Allowed when the user holds at least one of these keys. */
  anyPerms?: readonly string[];
  userTypes?: string[];
  children: ReactNode;
  fallback?: ReactNode;
}

export function Can({ perm, anyPerms, userTypes, children, fallback = null }: CanProps) {
  const user = useAuthStore((s) => s.user);
  const permStatus = usePermissionStatus(perm);
  const anyPermStatus = usePermissionAnyStatus(anyPerms);

  if (!user) {
    return <>{fallback}</>;
  }

  if (userTypes && userTypes.length > 0 && !userTypes.includes(user.user_type)) {
    return <>{fallback}</>;
  }

  // Loading or denied both render the fallback: hiding is never a pass.
  if (permStatus !== "allowed" || anyPermStatus !== "allowed") {
    return <>{fallback}</>;
  }

  return <>{children}</>;
}

interface ProtectedRouteProps {
  children: ReactNode;
  perm?: string;
  /** Allowed when the user holds at least one of these keys. */
  anyPerms?: readonly string[];
  userTypes?: string[];
}

export function ProtectedRoute({ children, perm, anyPerms, userTypes }: ProtectedRouteProps) {
  const { isAuthenticated, isRestoring, user } = useAuthStore();
  const location = useLocation();
  const permStatus = usePermissionStatus(perm);
  const anyPermStatus = usePermissionAnyStatus(anyPerms);

  if (isRestoring || permStatus === "loading" || anyPermStatus === "loading") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-canvas">
        <div className="h-6 w-6 animate-spin rounded-full border-2 border-primary border-t-transparent" />
      </div>
    );
  }

  if (!isAuthenticated || !user) {
    return <Navigate to="/login" state={{ from: location }} replace />;
  }

  if (user.must_change_password && location.pathname !== "/force-change-password") {
    return <Navigate to="/force-change-password" replace />;
  }

  if (userTypes && userTypes.length > 0 && !userTypes.includes(user.user_type)) {
    return <Navigate to="/403" replace />;
  }

  if (permStatus !== "allowed" || anyPermStatus !== "allowed") {
    return <Navigate to="/403" replace />;
  }

  return <>{children}</>;
}
