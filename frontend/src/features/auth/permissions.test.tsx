import { describe, it, expect, beforeEach } from "vitest";
import { render, screen, renderHook } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import {
  Can,
  DASHBOARD_MODULE_VIEW_PERMISSIONS,
  ProtectedRoute,
  normalizeUserType,
  usePermission,
  usePermissionAnyStatus,
  usePermissionStatus,
} from "@/features/auth/permissions";
import { useAuthStore, type AuthUser } from "@/features/auth/store/authStore";

/**
 * Batch C (P0 role-permission fix) — frontend permission tests.
 *
 * The backend is the only gate; these tests pin the UI side of the
 * contract:
 * - a permission is granted only when the server-issued semantic key is
 *   present in `user.permissions`;
 * - `user_type` (`admin` / `superadmin` / `teacher`) alone never grants;
 * - the `"*"` wildcard never grants;
 * - while the permission list is still loading (`permissions === undefined`)
 *   access is denied (loading state), never passed through.
 */

function makeUser(overrides: Partial<AuthUser> = {}): AuthUser {
  return {
    id: "u-1",
    username: "tester",
    full_name: "Test User",
    phone: "01700000000",
    email: "test@example.com",
    user_type: "staff",
    institution_id: "inst-1",
    roles: ["staff"],
    permissions: [],
    ...overrides,
  };
}

/** Put a user into the store with a valid session (refresh token present). */
function loginAs(user: AuthUser) {
  useAuthStore.getState().setTokens("access-token", "refresh-token");
  useAuthStore.getState().setUser(user);
}

beforeEach(() => {
  useAuthStore.getState().logout();
  useAuthStore.getState().setIsRestoring(false);
});

describe("usePermissionStatus / usePermission", () => {
  it("denies while permissions are loading (permissions === undefined)", () => {
    loginAs(makeUser({ permissions: undefined }));
    const { result } = renderHook(() => usePermissionStatus("fees.view"));
    expect(result.current).toBe("loading");

    const { result: boolResult } = renderHook(() => usePermission("fees.view"));
    expect(boolResult.current).toBe(false);
  });

  it("denies while the session is restoring, even with permissions present", () => {
    loginAs(makeUser({ permissions: ["fees.view"] }));
    useAuthStore.getState().setIsRestoring(true);
    const { result } = renderHook(() => usePermissionStatus("fees.view"));
    expect(result.current).toBe("loading");
    expect(renderHook(() => usePermission("fees.view")).result.current).toBe(false);
  });

  it("denies when the user lacks the key", () => {
    loginAs(makeUser({ permissions: ["fees.view"] }));
    expect(renderHook(() => usePermission("fees.collect_payment")).result.current).toBe(false);
    expect(renderHook(() => usePermissionStatus("fees.collect_payment")).result.current).toBe("denied");
  });

  it("allows when the user holds the key", () => {
    loginAs(makeUser({ permissions: ["fees.view", "fees.collect_payment"] }));
    expect(renderHook(() => usePermission("fees.collect_payment")).result.current).toBe(true);
    expect(renderHook(() => usePermissionStatus("fees.collect_payment")).result.current).toBe("allowed");
  });

  it("never allows via user_type admin alone", () => {
    loginAs(makeUser({ user_type: "admin", permissions: [] }));
    expect(renderHook(() => usePermission("fees.view")).result.current).toBe(false);
    expect(renderHook(() => usePermission("payroll.approve")).result.current).toBe(false);
    expect(renderHook(() => usePermission("fees.collect_payment")).result.current).toBe(false);
  });

  it("never allows via user_type superadmin alone", () => {
    loginAs(makeUser({ user_type: "superadmin", permissions: [] }));
    expect(renderHook(() => usePermission("fees.view")).result.current).toBe(false);
    expect(renderHook(() => usePermission("payroll.mark_paid")).result.current).toBe(false);
  });

  it("never allows a teacher via the old hardcoded bypass list", () => {
    loginAs(makeUser({ user_type: "teacher", permissions: [] }));
    expect(renderHook(() => usePermission("exams.enter_marks")).result.current).toBe(false);
    expect(renderHook(() => usePermission("exams.view")).result.current).toBe(false);
    expect(renderHook(() => usePermission("academics.view")).result.current).toBe(false);
    expect(renderHook(() => usePermission("attendance.view")).result.current).toBe(false);
    // ...but a teacher WITH the server-issued key is allowed.
    loginAs(makeUser({ user_type: "teacher", permissions: ["exams.enter_marks"] }));
    expect(renderHook(() => usePermission("exams.enter_marks")).result.current).toBe(true);
    expect(renderHook(() => usePermission("exams.view")).result.current).toBe(false);
  });

  it("never allows via the \"*\" wildcard", () => {
    loginAs(makeUser({ user_type: "superadmin", permissions: ["*"] }));
    expect(renderHook(() => usePermission("fees.view")).result.current).toBe(false);
    expect(renderHook(() => usePermission("fees.collect_payment")).result.current).toBe(false);
  });

  it("allows auth-only surfaces with no key required", () => {
    loginAs(makeUser({ permissions: [] }));
    expect(renderHook(() => usePermission(undefined)).result.current).toBe(true);
  });

  it("denies when there is no user at all", () => {
    const { result } = renderHook(() => usePermissionStatus("fees.view"));
    expect(result.current).toBe("denied");
  });
});

describe("usePermissionAnyStatus", () => {
  it("allows when the user holds at least one of the keys", () => {
    loginAs(makeUser({ permissions: ["students.view"] }));
    const { result } = renderHook(() => usePermissionAnyStatus(DASHBOARD_MODULE_VIEW_PERMISSIONS));
    expect(result.current).toBe("allowed");
  });

  it("denies when the user holds none of the keys", () => {
    loginAs(makeUser({ permissions: ["audit.view"] }));
    const { result } = renderHook(() => usePermissionAnyStatus(DASHBOARD_MODULE_VIEW_PERMISSIONS));
    expect(result.current).toBe("denied");
  });

  it("denies (loading) while permissions are loading", () => {
    loginAs(makeUser({ permissions: undefined }));
    const { result } = renderHook(() => usePermissionAnyStatus(DASHBOARD_MODULE_VIEW_PERMISSIONS));
    expect(result.current).toBe("loading");
  });
});

describe("normalizeUserType", () => {
  it("normalises super_admin to superadmin for display/landing only", () => {
    expect(normalizeUserType("super_admin")).toBe("superadmin");
    expect(normalizeUserType("superadmin")).toBe("superadmin");
    expect(normalizeUserType("admin")).toBe("admin");
    expect(normalizeUserType(undefined)).toBeUndefined();
  });
});

describe("Can", () => {
  it("renders children only when the key is held", () => {
    loginAs(makeUser({ permissions: ["payroll.approve"] }));
    render(
      <Can perm="payroll.approve" fallback={<span>hidden</span>}>
        <span>approve button</span>
      </Can>,
    );
    expect(screen.getByText("approve button")).toBeInTheDocument();
  });

  it("renders the fallback for an admin without the key", () => {
    loginAs(makeUser({ user_type: "admin", permissions: [] }));
    render(
      <Can perm="payroll.approve" fallback={<span>hidden</span>}>
        <span>approve button</span>
      </Can>,
    );
    expect(screen.getByText("hidden")).toBeInTheDocument();
    expect(screen.queryByText("approve button")).not.toBeInTheDocument();
  });

  it("renders the fallback while permissions are loading", () => {
    loginAs(makeUser({ permissions: undefined }));
    render(
      <Can perm="payroll.approve" fallback={<span>hidden</span>}>
        <span>approve button</span>
      </Can>,
    );
    expect(screen.getByText("hidden")).toBeInTheDocument();
  });
});

function renderProtectedRoute(user: AuthUser, perm?: string, anyPerms?: readonly string[]) {
  loginAs(user);
  return render(
    <MemoryRouter initialEntries={["/protected"]}>
      <Routes>
        <Route
          path="/protected"
          element={
            <ProtectedRoute perm={perm} anyPerms={anyPerms}>
              <div>protected page</div>
            </ProtectedRoute>
          }
        />
        <Route path="/403" element={<div>forbidden page</div>} />
        <Route path="/login" element={<div>login page</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("ProtectedRoute", () => {
  it("shows a loading state (not the page, not /403) while permissions load", () => {
    const { container } = renderProtectedRoute(makeUser({ permissions: undefined }), "fees.collect_payment");
    expect(container.querySelector(".animate-spin")).not.toBeNull();
    expect(screen.queryByText("protected page")).not.toBeInTheDocument();
    expect(screen.queryByText("forbidden page")).not.toBeInTheDocument();
  });

  it("redirects an admin without the key to /403", () => {
    renderProtectedRoute(makeUser({ user_type: "admin", permissions: [] }), "fees.collect_payment");
    expect(screen.getByText("forbidden page")).toBeInTheDocument();
  });

  it("renders the page when the key is held", () => {
    renderProtectedRoute(makeUser({ permissions: ["fees.collect_payment"] }), "fees.collect_payment");
    expect(screen.getByText("protected page")).toBeInTheDocument();
  });

  it("guards /system with the dashboard perm set", () => {
    renderProtectedRoute(makeUser({ permissions: ["students.view"] }), undefined, DASHBOARD_MODULE_VIEW_PERMISSIONS);
    expect(screen.getByText("protected page")).toBeInTheDocument();
  });

  it("denies /system to a user holding none of the dashboard keys", () => {
    renderProtectedRoute(makeUser({ permissions: ["audit.view"] }), undefined, DASHBOARD_MODULE_VIEW_PERMISSIONS);
    expect(screen.getByText("forbidden page")).toBeInTheDocument();
  });
});
