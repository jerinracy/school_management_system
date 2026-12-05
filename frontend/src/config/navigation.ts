import { DASHBOARD_MODULE_VIEW_PERMISSIONS } from "@/features/auth/permissions";

export interface NavSubItemConfig {
  id: string;
  to: string;
  labelKey: string;
  permission?: string;
  /**
   * Visible when the user holds ANY of these keys. Used instead of
   * `permission` when one nav entry groups destinations with different
   * permission keys.
   */
  permissionsAny?: readonly string[];
  /**
   * Plain-language label used when `labelKey` has no translation yet
   * (e.g. a newly added nav entry whose locale keys are still pending).
   * The English locale is the i18n fallback, so this is a stop-gap, not
   * a replacement for adding the key to `en.json` / `bn.json`.
   */
  labelFallback?: string;
  end?: boolean;
}

export interface NavItemConfig {
  id: string;
  to: string;
  labelKey: string;
  iconName:
    | "overview"
    | "institution"
    | "academics"
    | "students"
    | "admissions"
    | "attendance"
    | "exams"
    | "results"
    | "fees"
    | "accounting"
    | "payroll"
    | "staff"
    | "devices"
    | "communications"
    | "calendar"
    | "operations"
    | "reports"
    | "audit"
    | "system";
  end?: boolean;
  permission?: string;
  /** Visible when the user holds ANY of these keys (see NavSubItemConfig). */
  permissionsAny?: readonly string[];
  labelFallback?: string;
  children?: NavSubItemConfig[];
}

export const SIDEBAR_NAV_ITEMS: NavItemConfig[] = [
  { id: "overview", to: "/", labelKey: "nav.overview", iconName: "overview", end: true },
  {
    id: "institution",
    to: "/institution/profile",
    labelKey: "nav.institution",
    iconName: "institution",
    permission: "institutions.view",
    children: [
      { id: "inst-profile", to: "/institution/profile", labelKey: "nav.institutionProfile", permission: "institutions.view", end: true },
      { id: "inst-branches", to: "/institution/branches", labelKey: "nav.branchesShifts", permission: "institutions.view" },
      { id: "inst-holidays", to: "/institution/holidays", labelKey: "nav.academicHolidays", permission: "institutions.view" },
    ],
  },
  {
    id: "academics",
    to: "/academics/classes",
    labelKey: "nav.academics",
    iconName: "academics",
    // Sessions live under Academics in nav but their route needs
    // `institutions.view`; the section is visible to holders of either key.
    permissionsAny: ["academics.view", "institutions.view"],
    children: [
      { id: "acad-sessions", to: "/institution/sessions", labelKey: "nav.sessionsTerms", permission: "institutions.view" },
      { id: "acad-classes", to: "/academics/classes", labelKey: "nav.classesSections", permission: "academics.view" },
      { id: "acad-subjects", to: "/academics/subjects", labelKey: "nav.subjects", permission: "academics.view" },
      { id: "acad-periods", to: "/academics/periods", labelKey: "nav.periodsRooms", permission: "academics.view" },
      { id: "acad-routine", to: "/academics/routine", labelKey: "nav.classRoutine", permission: "academics.view" },
      { id: "acad-substitutes", to: "/academics/substitutes", labelKey: "nav.teacherSubstitutes", permission: "academics.view" },
      { id: "acad-copy", to: "/academics/copy-session", labelKey: "nav.copySession", permission: "academics.manage" },
    ],
  },
  {
    id: "students",
    to: "/students",
    labelKey: "nav.students",
    iconName: "students",
    permission: "students.view",
    children: [
      { id: "stud-directory", to: "/students", labelKey: "nav.studentDirectory", permission: "students.view", end: true },
      { id: "stud-new", to: "/students/new", labelKey: "nav.enrollStudent", permission: "students.manage" },
      { id: "stud-guardians", to: "/students/guardians", labelKey: "nav.guardiansDirectory", permission: "students.view" },
    ],
  },
  {
    id: "admissions",
    to: "/admissions",
    labelKey: "nav.admissions",
    iconName: "admissions",
    permission: "admissions.view",
  },
  {
    id: "attendance",
    to: "/attendance",
    labelKey: "nav.attendance",
    iconName: "attendance",
    permission: "attendance.view",
    children: [
      { id: "att-daily", to: "/attendance", labelKey: "nav.dailyAttendance", permission: "attendance.view", end: true },
      { id: "att-periods", to: "/attendance/periods", labelKey: "nav.periodAttendance", permission: "attendance.view" },
      { id: "att-corrections", to: "/attendance/corrections", labelKey: "nav.attendanceCorrections", permission: "attendance.view" },
      { id: "att-policies", to: "/attendance/policies", labelKey: "nav.attendancePolicies", permission: "attendance.view" },
    ],
  },
  {
    id: "exams",
    to: "/exams",
    labelKey: "nav.exams",
    iconName: "exams",
    permission: "exams.view",
    children: [
      { id: "exams-list", to: "/exams", labelKey: "nav.examsList", permission: "exams.view", end: true },
      // Mark entry is a write page: it needs `exams.enter_marks`, not `exams.view`.
      { id: "exams-marks", to: "/exams/marks", labelKey: "nav.markEntry", permission: "exams.enter_marks" },
      { id: "exams-admit", to: "/exams/admit-cards", labelKey: "nav.admitCards", permission: "exams.view" },
    ],
  },
  {
    id: "results",
    to: "/results",
    labelKey: "nav.results",
    iconName: "results",
    permission: "results.view",
    children: [
      { id: "res-dashboard", to: "/results", labelKey: "nav.resultsDashboard", permission: "results.view", end: true },
      { id: "res-tabulation", to: "/results/tabulation", labelKey: "nav.tabulationSheet", permission: "results.view" },
      { id: "res-report-cards", to: "/results/report-cards", labelKey: "nav.reportCards", permission: "results.view" },
      { id: "res-scales", to: "/results/grading-scales", labelKey: "nav.gradingScales", permission: "results.view" },
    ],
  },
  {
    id: "fees",
    to: "/fees/invoices",
    labelKey: "nav.fees",
    iconName: "fees",
    permission: "fees.view",
    children: [
      { id: "fees-invoices", to: "/fees/invoices", labelKey: "nav.invoicesList", permission: "fees.view" },
      // Batch C: `fees.change` is deleted; counter collection is `fees.collect_payment`.
      { id: "fees-collect", to: "/fees/collect", labelKey: "nav.counterCollect", permission: "fees.collect_payment" },
      { id: "fees-receive-payments", to: "/fees/receive-payments", labelKey: "nav.receiveStudentPayment", permission: "fees.view_collection" },
      { id: "fees-receipts", to: "/fees/receipts", labelKey: "nav.moneyReceipts", permission: "fees.view" },
      { id: "fees-structures", to: "/fees/structures", labelKey: "nav.feeStructures", permission: "fees.view" },
      { id: "fees-waivers", to: "/fees/waivers", labelKey: "nav.waivers", permission: "fees.view" },
      { id: "fees-due-list", to: "/fees/due-list", labelKey: "nav.dueList", permission: "fees.view" },
    ],
  },
  {
    id: "accounting",
    to: "/accounting/cashbook",
    labelKey: "nav.accounting",
    iconName: "accounting",
    permission: "accounting.view",
    children: [
      { id: "acc-cashbook", to: "/accounting/cashbook", labelKey: "nav.cashbook", permission: "accounting.view" },
    ],
  },
  {
    id: "payroll",
    to: "/payroll/runs",
    labelKey: "nav.payroll",
    iconName: "payroll",
    permission: "payroll.view",
    children: [
      { id: "payroll-runs", to: "/payroll/runs", labelKey: "nav.payrollRuns", permission: "payroll.view" },
      // Salary profiles / structures / loans are generate-review config:
      // they need `payroll.manage`, not the list-view key.
      { id: "payroll-profiles", to: "/payroll/profiles", labelKey: "nav.salaryProfiles", permission: "payroll.manage" },
      { id: "payroll-structures", to: "/payroll/structures", labelKey: "nav.salaryStructures", permission: "payroll.manage" },
      { id: "payroll-loans", to: "/payroll/loans", labelKey: "nav.staffLoans", permission: "payroll.manage" },
      { id: "payroll-payslips", to: "/payroll/payslips", labelKey: "nav.payslipsArchive", permission: "payroll.view" },
    ],
  },
  {
    id: "staff",
    to: "/staff",
    labelKey: "nav.staff",
    iconName: "staff",
    permission: "staff.view",
    children: [
      { id: "staff-directory", to: "/staff", labelKey: "nav.staffDirectory", permission: "staff.view", end: true },
      { id: "staff-new", to: "/staff/new", labelKey: "nav.onboardStaff", permission: "staff.manage" },
      // Batch C: both routes existed but had no nav entry (orphans).
      // `nav.staffDepartments` / `nav.staffLeaves` have no locale keys yet;
      // `labelFallback` renders until they are added to en.json / bn.json.
      { id: "staff-departments", to: "/staff/departments", labelKey: "nav.staffDepartments", labelFallback: "Departments & Designations", permission: "staff.view" },
      { id: "staff-leaves", to: "/staff/leaves", labelKey: "nav.staffLeaves", labelFallback: "Staff Leaves", permission: "staff.view" },
    ],
  },
  {
    id: "devices",
    to: "/devices",
    labelKey: "nav.devices",
    iconName: "devices",
    permission: "devices.view",
  },
  {
    id: "communications",
    to: "/communications/sms",
    labelKey: "nav.communications",
    iconName: "communications",
    permission: "communications.view",
    children: [
      { id: "comm-sms", to: "/communications/sms", labelKey: "nav.smsGateway", permission: "communications.view" },
      { id: "comm-notices", to: "/communications/notices", labelKey: "nav.noticeBoard", permission: "communications.view" },
      { id: "comm-templates", to: "/communications/templates", labelKey: "nav.messageTemplates", permission: "communications.view" },
      { id: "comm-deliveries", to: "/communications/deliveries", labelKey: "nav.deliveryLogs", permission: "communications.view" },
      { id: "comm-emergency", to: "/communications/emergency", labelKey: "nav.emergencyAlerts", permission: "communications.view" },
    ],
  },
  {
    id: "calendar",
    to: "/events/calendar",
    labelKey: "nav.calendar",
    iconName: "calendar",
    permission: "events.view",
  },
  {
    id: "operations",
    to: "/operations/homework",
    labelKey: "nav.operations",
    iconName: "operations",
    // The parent groups four modules with different view keys; it is shown
    // to anyone holding at least one of them, and each child carries its
    // own key (a homework-only user must not see Library/Transport/Hostel).
    permissionsAny: ["homework.view", "library.view", "transport.view", "hostel.view"],
    children: [
      { id: "ops-homework", to: "/operations/homework", labelKey: "nav.homework", permission: "homework.view" },
      { id: "ops-library", to: "/operations/library/books", labelKey: "nav.libraryCatalog", permission: "library.view" },
      { id: "ops-circulation", to: "/operations/library/circulation", labelKey: "nav.libraryCirculation", permission: "library.view" },
      { id: "ops-transport", to: "/operations/transport/vehicles", labelKey: "nav.transportFleet", permission: "transport.view" },
      { id: "ops-routes", to: "/operations/transport/routes", labelKey: "nav.transportRoutes", permission: "transport.view" },
      { id: "ops-hostel", to: "/operations/hostel/rooms", labelKey: "nav.hostelDorms", permission: "hostel.view" },
      { id: "ops-allocations", to: "/operations/hostel/allocations", labelKey: "nav.hostelAllocations", permission: "hostel.view" },
    ],
  },
  {
    id: "reports",
    to: "/reports/definitions",
    labelKey: "nav.reports",
    iconName: "reports",
    permission: "reports.view",
    children: [
      { id: "rep-definitions", to: "/reports/definitions", labelKey: "nav.reportDefinitions", permission: "reports.view" },
      { id: "rep-exports", to: "/reports/exports", labelKey: "nav.reportExports", permission: "reports.view" },
      { id: "rep-imports", to: "/reports/imports", labelKey: "nav.bulkImports", permission: "reports.manage" },
    ],
  },
  {
    id: "audit",
    to: "/audit/logs",
    labelKey: "nav.audit",
    iconName: "audit",
    permission: "audit.view",
    children: [
      { id: "aud-logs", to: "/audit/logs", labelKey: "nav.auditLogs", permission: "audit.view" },
      { id: "aud-activities", to: "/audit/activities", labelKey: "nav.activityLogs", permission: "audit.view" },
    ],
  },
  {
    id: "system",
    to: "/system",
    labelKey: "nav.settings",
    iconName: "system",
    // Batch C: `system.view` is deleted (it was a nav-only fiction; the
    // route had no guard at all). System Health is shown to anyone holding
    // at least one dashboard module view key — the same set that guards
    // the `/system` route in App.tsx.
    permissionsAny: DASHBOARD_MODULE_VIEW_PERMISSIONS,
  },
];
