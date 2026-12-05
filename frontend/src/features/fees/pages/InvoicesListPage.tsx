import { useState, useEffect, useCallback, useRef } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import {
  FileText,
  Search,
  CheckCircle,
  AlertCircle,
  Clock,
  Ban,
  ArrowRight,
  CreditCard,
  ShieldAlert,
  X,
  Users,
  Wallet,
  RotateCcw,
  Calendar,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { feesApi, type InvoiceItem } from "@/features/fees/api/feesApi";
import { ReceivePaymentModal, RemovePenaltyModal } from "@/features/fees/components/ReceivePaymentModal";
import { apiClient } from "@/lib/api-client";

interface StudentSuggestion {
  id: string;
  student_id: string;
  name_en: string;
  active_enrollment?: {
    roll_no?: number | string | null;
    class_name?: string;
    section_name?: string;
  } | null;
}

const MONTHS = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

function formatMoney(val: string | number | undefined) {
  return Number(val || 0).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

function getInitials(name: string) {
  return name
    .split(" ")
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]?.toUpperCase() || "")
    .join("");
}

export default function InvoicesListPage() {
  const { t } = useTranslation();

  const currentMonth = String(new Date().getMonth() + 1);
  const [invoices, setInvoices] = useState<InvoiceItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [selectedStudentId, setSelectedStudentId] = useState<string>("");
  const [suggestions, setSuggestions] = useState<StudentSuggestion[]>([]);
  const [showSuggestions, setShowSuggestions] = useState(false);
  const searchWrapperRef = useRef<HTMLDivElement | null>(null);

  const [statusFilter, setStatusFilter] = useState<string>("unpaid");
  const [monthFilter, setMonthFilter] = useState<string>(currentMonth);
  const [classFilter, setClassFilter] = useState<string>("");
  const [sectionFilter, setSectionFilter] = useState<string>("");
  const [classes, setClasses] = useState<Array<{ id: string; name: string }>>([]);
  const [sections, setSections] = useState<Array<{ id: string; name: string; class_level?: string }>>([]);

  // Modals
  const [payInvoice, setPayInvoice] = useState<InvoiceItem | null>(null);
  const [penaltyInvoice, setPenaltyInvoice] = useState<InvoiceItem | null>(null);

  const fetchInvoices = useCallback(async () => {
    setLoading(true);
    try {
      const isCurrentMonth = monthFilter === String(new Date().getMonth() + 1);
      const res = await feesApi.getInvoices({
        student: selectedStudentId || undefined,
        search: !selectedStudentId && search.trim() ? search.trim() : undefined,
        status: statusFilter !== "all" ? statusFilter : undefined,
        billing_month: monthFilter !== "all" ? Number(monthFilter) : undefined,
        billing_year: monthFilter !== "all" ? new Date().getFullYear() : undefined,
        class_level: classFilter || undefined,
        section: sectionFilter || undefined,
        auto_sync: isCurrentMonth,
      });
      setInvoices((res as { results?: InvoiceItem[] }).results ?? []);
    } catch {
      // ignore
    } finally {
      setLoading(false);
    }
  }, [selectedStudentId, search, statusFilter, monthFilter, classFilter, sectionFilter]);

  const fetchOptions = useCallback(async () => {
    try {
      const [classRes, sectRes] = await Promise.all([
        apiClient.GET("/api/v1/academics/classes/"),
        apiClient.GET("/api/v1/academics/sections/" as never),
      ]);
      if (classRes.data && "results" in classRes.data) {
        setClasses(classRes.data.results);
      }
      const sectData = (sectRes as { data?: { results?: Array<{ id: string; name: string; class_level?: string }> } }).data;
      if (sectData?.results) {
        setSections(sectData.results);
      }
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    void fetchInvoices();
  }, [fetchInvoices]);

  useEffect(() => {
    void fetchOptions();
  }, [fetchOptions]);

  // Close suggestions on outside click
  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (searchWrapperRef.current && !searchWrapperRef.current.contains(e.target as Node)) {
        setShowSuggestions(false);
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  // Student search suggestions (by name, ID, or roll)
  useEffect(() => {
    if (selectedStudentId || !search.trim()) {
      setSuggestions([]);
      return;
    }
    const timer = setTimeout(() => {
      void (async () => {
        try {
          const res = await apiClient.GET("/api/v1/students/", {
            params: { query: { search: search.trim(), page_size: 8 } } as never,
          });
          const data = (res as { data?: { results?: StudentSuggestion[] } }).data;
          setSuggestions(data?.results ?? []);
          setShowSuggestions(true);
        } catch {
          setSuggestions([]);
        }
      })();
    }, 250);
    return () => clearTimeout(timer);
  }, [search, selectedStudentId]);

  const totalDue = invoices.reduce((sum, inv) => sum + Number(inv.due_amount || 0), 0);
  const totalPaid = invoices.reduce((sum, inv) => sum + Number(inv.paid_amount || 0), 0);
  const totalPenalty = invoices.reduce((sum, inv) => sum + Number(inv.fine_amount || 0), 0);
  const totalPayable = invoices.reduce((sum, inv) => sum + Number(inv.total_payable || 0), 0);
  const overdueCount = invoices.filter((i) => i.status === "overdue").length;

  const hasActiveFilters =
    Boolean(search) ||
    Boolean(selectedStudentId) ||
    statusFilter !== "unpaid" ||
    monthFilter !== currentMonth ||
    Boolean(classFilter) ||
    Boolean(sectionFilter);

  const resetFilters = () => {
    setSearch("");
    setSelectedStudentId("");
    setSuggestions([]);
    setShowSuggestions(false);
    setStatusFilter("unpaid");
    setMonthFilter(currentMonth);
    setClassFilter("");
    setSectionFilter("");
  };

  const getStatusBadge = (status: string) => {
    switch (status) {
      case "paid":
        return (
          <span className="inline-flex items-center gap-1 text-[11px] font-semibold px-2.5 py-0.5 rounded-full bg-emerald-100 text-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-400">
            <CheckCircle className="h-3 w-3" />
            {t("fees.statusPaid", "Paid")}
          </span>
        );
      case "partially_paid":
        return (
          <span className="inline-flex items-center gap-1 text-[11px] font-semibold px-2.5 py-0.5 rounded-full bg-blue-100 text-blue-800 dark:bg-blue-950/40 dark:text-blue-400">
            <Clock className="h-3 w-3" />
            {t("fees.statusPartial", "Partially Paid")}
          </span>
        );
      case "overdue":
        return (
          <span className="inline-flex items-center gap-1 text-[11px] font-semibold px-2.5 py-0.5 rounded-full bg-rose-100 text-rose-800 dark:bg-rose-950/40 dark:text-rose-400">
            <AlertCircle className="h-3 w-3" />
            {t("fees.statusOverdue", "Overdue")}
          </span>
        );
      case "cancelled":
        return (
          <span className="inline-flex items-center gap-1 text-[11px] font-semibold px-2.5 py-0.5 rounded-full bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-400">
            <Ban className="h-3 w-3" />
            {t("fees.statusCancelled", "Cancelled")}
          </span>
        );
      default:
        return (
          <span className="inline-flex items-center gap-1 text-[11px] font-semibold px-2.5 py-0.5 rounded-full bg-amber-100 text-amber-800 dark:bg-amber-950/40 dark:text-amber-400">
            <Clock className="h-3 w-3" />
            {t("fees.statusIssued", "Unpaid")}
          </span>
        );
    }
  };

  const statusTabs = [
    { key: "unpaid", label: t("fees.statusDueOnly", "Due / Unpaid") },
    { key: "overdue", label: t("fees.statusOverdue", "Overdue") },
    { key: "partially_paid", label: t("fees.statusPartial", "Partially Paid") },
    { key: "paid", label: t("fees.statusPaid", "Paid") },
    { key: "all", label: t("common.allStatus", "All") },
  ];

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 border-b border-slate-200 dark:border-slate-800 pb-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-slate-100 flex items-center gap-2.5">
            <span className="p-2 rounded-xl bg-emerald-50 dark:bg-emerald-950/40 text-emerald-600 dark:text-emerald-400">
              <FileText className="h-5 w-5" />
            </span>
            {t("fees.invoicesAndBilling", "Student Dues & Billing")}
          </h1>
          <p className="text-sm text-slate-500 mt-1">
            {t(
              "fees.invoicesSubtitle",
              "Automatic monthly student dues with previous-month arrears, overdue penalties, and payment collection."
            )}
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Link to="/fees/receive">
            <Button className="gap-2 bg-emerald-600 hover:bg-emerald-700 text-white shadow-sm">
              <CreditCard className="h-4 w-4" />
              {t("fees.receivePayment", "Receive Payment")}
            </Button>
          </Link>
        </div>
      </div>

      {/* KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 shadow-sm flex items-center gap-3.5">
          <div className="p-2.5 rounded-xl bg-rose-50 dark:bg-rose-950/40 text-rose-600 dark:text-rose-400">
            <Wallet className="h-5 w-5" />
          </div>
          <div>
            <span className="text-xs font-medium text-slate-500 block">{t("fees.totalDueAmount", "Total Due Balance")}</span>
            <span className="text-xl font-bold font-mono text-rose-600 dark:text-rose-400">
              ৳{formatMoney(totalDue)}
            </span>
          </div>
        </div>

        <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 shadow-sm flex items-center gap-3.5">
          <div className="p-2.5 rounded-xl bg-emerald-50 dark:bg-emerald-950/40 text-emerald-600 dark:text-emerald-400">
            <CheckCircle className="h-5 w-5" />
          </div>
          <div>
            <span className="text-xs font-medium text-slate-500 block">{t("fees.totalCollected", "Total Collected")}</span>
            <span className="text-xl font-bold font-mono text-emerald-600 dark:text-emerald-400">
              ৳{formatMoney(totalPaid)}
            </span>
          </div>
        </div>

        <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 shadow-sm flex items-center gap-3.5">
          <div className="p-2.5 rounded-xl bg-amber-50 dark:bg-amber-950/40 text-amber-600 dark:text-amber-400">
            <AlertCircle className="h-5 w-5" />
          </div>
          <div>
            <span className="text-xs font-medium text-slate-500 block">
              {t("fees.overdueAndPenalty", "Penalties / Overdue")}
            </span>
            <div className="flex items-baseline gap-2">
              <span className="text-xl font-bold font-mono text-amber-600 dark:text-amber-400">
                ৳{formatMoney(totalPenalty)}
              </span>
              <span className="text-xs text-slate-400">({overdueCount} overdue)</span>
            </div>
          </div>
        </div>

        <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 shadow-sm flex items-center gap-3.5">
          <div className="p-2.5 rounded-xl bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300">
            <Users className="h-5 w-5" />
          </div>
          <div>
            <span className="text-xs font-medium text-slate-500 block">{t("fees.totalInvoices", "Students Shown")}</span>
            <span className="text-xl font-bold font-mono text-slate-900 dark:text-slate-100">
              {invoices.length}
            </span>
          </div>
        </div>
      </div>

      {/* Filter & Search Card */}
      <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 shadow-sm space-y-3">
        {/* Quick Status Tabs */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="inline-flex flex-wrap items-center gap-1 p-1 rounded-lg bg-slate-100 dark:bg-slate-800/80">
            {statusTabs.map((tab) => {
              const active = statusFilter === tab.key;
              return (
                <button
                  key={tab.key}
                  type="button"
                  onClick={() => setStatusFilter(tab.key)}
                  className={`px-3 py-1.5 rounded-md text-xs font-semibold transition-all ${
                    active
                      ? "bg-white dark:bg-slate-900 text-slate-900 dark:text-slate-100 shadow-sm"
                      : "text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200"
                  }`}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>

          {hasActiveFilters && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={resetFilters}
              className="h-8 gap-1.5 text-xs text-slate-500 hover:text-slate-800"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              {t("common.resetFilters", "Reset Filters")}
            </Button>
          )}
        </div>

        {/* Search + Dropdowns */}
        <div className="flex flex-col lg:flex-row items-stretch lg:items-center gap-3">
          <div ref={searchWrapperRef} className="relative flex-1 min-w-0">
            <Search className="absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
            <Input
              placeholder={t("fees.searchStudentRollPrompt", "Search student name, ID, or roll...")}
              value={search}
              onFocus={() => {
                if (suggestions.length > 0) setShowSuggestions(true);
              }}
              onChange={(e) => {
                setSearch(e.target.value);
                if (selectedStudentId) setSelectedStudentId("");
              }}
              className="pl-9 pr-8 bg-slate-50/60 dark:bg-slate-950/40"
            />
            {(search || selectedStudentId) && (
              <button
                type="button"
                onClick={() => {
                  setSearch("");
                  setSelectedStudentId("");
                  setSuggestions([]);
                  setShowSuggestions(false);
                }}
                className="absolute right-2.5 top-2.5 text-slate-400 hover:text-slate-600"
                aria-label="Clear search"
              >
                <X className="h-4 w-4" />
              </button>
            )}
            {showSuggestions && suggestions.length > 0 && !selectedStudentId && (
              <div className="absolute z-50 w-full mt-1 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-lg shadow-xl max-h-60 overflow-y-auto divide-y divide-slate-100 dark:divide-slate-800">
                {suggestions.map((stu) => (
                  <button
                    type="button"
                    key={stu.id}
                    onClick={() => {
                      setSelectedStudentId(stu.id);
                      setSearch(stu.name_en);
                      setShowSuggestions(false);
                    }}
                    className="w-full text-left px-3.5 py-2.5 text-xs hover:bg-emerald-50/60 dark:hover:bg-slate-800 flex items-center justify-between transition-colors"
                  >
                    <div>
                      <span className="font-semibold text-slate-900 dark:text-slate-100 block">
                        {stu.name_en}
                      </span>
                      <span className="text-[11px] text-slate-500">
                        {stu.active_enrollment?.class_name || "—"}
                        {stu.active_enrollment?.section_name
                          ? ` • ${stu.active_enrollment.section_name}`
                          : ""}
                        {stu.active_enrollment?.roll_no
                          ? ` • Roll ${stu.active_enrollment.roll_no}`
                          : ""}
                      </span>
                    </div>
                    <span className="font-mono text-xs px-2 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300">
                      {stu.student_id}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 lg:flex items-center gap-2">
            <select
              value={monthFilter}
              onChange={(e) => setMonthFilter(e.target.value)}
              aria-label={t("fees.month", "Month")}
              className="h-10 px-3 rounded-md border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm sm:w-36"
            >
              <option value="all">{t("fees.allMonths", "All Months")}</option>
              {MONTHS.map((m, idx) => (
                <option key={m} value={String(idx + 1)}>
                  {m}
                </option>
              ))}
            </select>

            <select
              value={classFilter}
              onChange={(e) => {
                setClassFilter(e.target.value);
                setSectionFilter("");
              }}
              aria-label={t("academics.class", "Class")}
              className="h-10 px-3 rounded-md border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm sm:w-36"
            >
              <option value="">{t("academics.allClasses", "All Classes")}</option>
              {classes.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>

            <select
              value={sectionFilter}
              onChange={(e) => setSectionFilter(e.target.value)}
              aria-label={t("academics.section", "Section")}
              className="h-10 px-3 rounded-md border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm sm:w-36"
            >
              <option value="">{t("academics.allSections", "All Sections")}</option>
              {sections
                .filter((s) => !classFilter || !s.class_level || s.class_level === classFilter)
                .map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
            </select>

            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              aria-label={t("common.status", "Status")}
              className="h-10 px-3 rounded-md border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm sm:w-36"
            >
              <option value="unpaid">{t("fees.statusDueOnly", "Due / Unpaid")}</option>
              <option value="paid">{t("fees.statusPaid", "Paid")}</option>
              <option value="partially_paid">{t("fees.statusPartial", "Partially Paid")}</option>
              <option value="overdue">{t("fees.statusOverdue", "Overdue")}</option>
              <option value="all">{t("common.allStatus", "All Statuses")}</option>
            </select>
          </div>
        </div>
      </div>

      {/* Student Dues Table */}
      <div className="border border-slate-200 dark:border-slate-800 rounded-xl bg-white dark:bg-slate-900 overflow-hidden shadow-sm">
        <div className="overflow-x-auto">
          <table className="w-full text-sm text-left border-collapse">
            <thead className="bg-slate-50 dark:bg-slate-800/50 text-slate-500 border-b border-slate-200 dark:border-slate-800 text-xs font-semibold">
              <tr>
                <th className="py-3.5 px-4">{t("students.student", "Student")}</th>
                <th className="py-3.5 px-4">{t("academics.classSection", "Class / Section")}</th>
                <th className="py-3.5 px-4">{t("fees.billingPeriod", "Period & Due Date")}</th>
                <th className="py-3.5 px-4">{t("fees.invoiceNo", "Ref #")}</th>
                <th className="py-3.5 px-4 text-right">{t("fees.penalty", "Penalty")}</th>
                <th className="py-3.5 px-4 text-right">{t("fees.totalPayable", "Payable")}</th>
                <th className="py-3.5 px-4 text-right">{t("fees.paidAmount", "Paid")}</th>
                <th className="py-3.5 px-4 text-right">{t("fees.dueAmount", "Due")}</th>
                <th className="py-3.5 px-4 text-center">{t("common.status", "Status")}</th>
                <th className="py-3.5 px-4 text-right">{t("common.actions", "Actions")}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
              {loading ? (
                <tr>
                  <td colSpan={10} className="py-12 text-center text-slate-500">
                    {t("common.loading", "Loading student dues...")}
                  </td>
                </tr>
              ) : invoices.length === 0 ? (
                <tr>
                  <td colSpan={10} className="py-14 text-center text-slate-500">
                    <FileText className="h-9 w-9 text-slate-300 mx-auto mb-2.5" />
                    <p className="font-medium text-slate-700 dark:text-slate-300">
                      {t("fees.noInvoicesFound", "No student billing records match the filter criteria.")}
                    </p>
                    {hasActiveFilters && (
                      <Button variant="outline" size="sm" onClick={resetFilters} className="mt-3 gap-1.5">
                        <RotateCcw className="h-3.5 w-3.5" />
                        {t("common.resetFilters", "Reset Filters")}
                      </Button>
                    )}
                  </td>
                </tr>
              ) : (
                invoices.map((inv) => {
                  const hasFine = Number(inv.fine_amount) > 0;
                  const hasWaivedFine = Number(inv.fine_waived_amount || 0) > 0;
                  const canPay =
                    (inv.status === "issued" || inv.status === "partially_paid" || inv.status === "overdue") &&
                    Number(inv.due_amount) > 0;

                  return (
                    <tr
                      key={inv.id}
                      className="hover:bg-slate-50/70 dark:hover:bg-slate-800/40 transition-colors"
                    >
                      <td className="py-3.5 px-4">
                        <div className="flex items-center gap-2.5">
                          <div className="h-8 w-8 rounded-full bg-emerald-50 dark:bg-emerald-950/50 text-emerald-700 dark:text-emerald-300 flex items-center justify-center text-xs font-bold shrink-0">
                            {getInitials(inv.student_name)}
                          </div>
                          <div className="min-w-0">
                            <Link
                              to={`/fees/invoices/${inv.id}`}
                              className="font-semibold text-slate-900 dark:text-slate-100 hover:text-emerald-600 dark:hover:text-emerald-400 block truncate"
                            >
                              {inv.student_name}
                            </Link>
                            <span className="font-mono text-[11px] text-slate-400 block">
                              {inv.student_code}
                              {inv.roll_number ? ` • Roll ${inv.roll_number}` : ""}
                            </span>
                          </div>
                        </div>
                      </td>

                      <td className="py-3.5 px-4 text-xs text-slate-600 dark:text-slate-400">
                        <span className="font-medium text-slate-700 dark:text-slate-300">
                          {inv.class_name || "—"}
                        </span>
                        {inv.section_name && (
                          <span className="text-slate-400 block">{inv.section_name}</span>
                        )}
                      </td>

                      <td className="py-3.5 px-4 text-xs">
                        <span className="font-medium text-slate-700 dark:text-slate-300 block">
                          {inv.billing_month
                            ? `${MONTHS[inv.billing_month - 1]} ${inv.billing_year || ""}`
                            : inv.title || inv.invoice_type}
                        </span>
                        {inv.due_date && (
                          <span
                            className={`inline-flex items-center gap-1 text-[11px] mt-0.5 ${
                              inv.status === "overdue"
                                ? "text-rose-600 dark:text-rose-400 font-medium"
                                : "text-slate-400"
                            }`}
                          >
                            <Calendar className="h-3 w-3" />
                            Due {inv.due_date}
                          </span>
                        )}
                      </td>

                      <td className="py-3.5 px-4 font-mono text-xs text-slate-500 dark:text-slate-400">
                        <Link
                          to={`/fees/invoices/${inv.id}`}
                          className="hover:underline hover:text-slate-900 dark:hover:text-slate-200"
                        >
                          {inv.invoice_number}
                        </Link>
                      </td>

                      <td className="py-3.5 px-4 text-right font-mono text-xs">
                        {hasFine ? (
                          <span className="text-amber-600 dark:text-amber-400 font-semibold">
                            ৳{formatMoney(inv.fine_amount)}
                          </span>
                        ) : hasWaivedFine ? (
                          <span className="text-emerald-600 dark:text-emerald-400 text-[11px]">
                            Waived
                          </span>
                        ) : (
                          <span className="text-slate-300 dark:text-slate-600">—</span>
                        )}
                      </td>

                      <td className="py-3.5 px-4 text-right font-mono font-medium text-slate-800 dark:text-slate-200">
                        ৳{formatMoney(inv.total_payable)}
                      </td>

                      <td className="py-3.5 px-4 text-right font-mono text-emerald-600 dark:text-emerald-400 font-medium">
                        ৳{formatMoney(inv.paid_amount)}
                      </td>

                      <td className="py-3.5 px-4 text-right font-mono text-rose-600 dark:text-rose-400 font-bold">
                        ৳{formatMoney(inv.due_amount)}
                      </td>

                      <td className="py-3.5 px-4 text-center">{getStatusBadge(inv.status)}</td>

                      <td className="py-3.5 px-4 text-right">
                        <div className="inline-flex items-center justify-end gap-1.5">
                          {canPay && (
                            <Button
                              variant="outline"
                              size="sm"
                              onClick={() => setPayInvoice(inv)}
                              className="h-8 gap-1 text-xs border-emerald-200 bg-emerald-50/50 text-emerald-700 hover:bg-emerald-100 dark:border-emerald-800 dark:bg-emerald-950/30 dark:text-emerald-300"
                            >
                              <CreditCard className="h-3.5 w-3.5" />
                              {t("fees.pay", "Pay")}
                            </Button>
                          )}
                          {hasFine && inv.status !== "paid" && inv.status !== "cancelled" && (
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() => setPenaltyInvoice(inv)}
                              className="h-8 gap-1 text-xs text-amber-600 hover:text-amber-700 hover:bg-amber-50 dark:hover:bg-amber-950/30"
                              title={t("fees.removePenalty", "Remove Penalty")}
                            >
                              <ShieldAlert className="h-3.5 w-3.5" />
                              {t("fees.removePenalty", "Remove Penalty")}
                            </Button>
                          )}
                          <Link to={`/fees/invoices/${inv.id}`}>
                            <Button variant="ghost" size="sm" className="h-8 gap-1 text-xs">
                              {t("common.view", "Details")}
                              <ArrowRight className="h-3.5 w-3.5" />
                            </Button>
                          </Link>
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {/* Summary Footer */}
        {!loading && invoices.length > 0 && (
          <div className="px-4 py-3 bg-slate-50/80 dark:bg-slate-800/40 border-t border-slate-200 dark:border-slate-800 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600 dark:text-slate-400">
            <span>
              Showing <strong className="text-slate-900 dark:text-slate-100">{invoices.length}</strong> record(s)
            </span>
            <div className="flex flex-wrap items-center gap-4 font-mono">
              <span>
                Payable: <strong className="text-slate-900 dark:text-slate-100">৳{formatMoney(totalPayable)}</strong>
              </span>
              <span>
                Paid: <strong className="text-emerald-600 dark:text-emerald-400">৳{formatMoney(totalPaid)}</strong>
              </span>
              <span>
                Net Due: <strong className="text-rose-600 dark:text-rose-400">৳{formatMoney(totalDue)}</strong>
              </span>
            </div>
          </div>
        )}
      </div>

      <ReceivePaymentModal
        open={Boolean(payInvoice)}
        onOpenChange={(open) => {
          if (!open) setPayInvoice(null);
        }}
        invoice={payInvoice}
        onSuccess={() => void fetchInvoices()}
      />

      <RemovePenaltyModal
        open={Boolean(penaltyInvoice)}
        onOpenChange={(open) => {
          if (!open) setPenaltyInvoice(null);
        }}
        invoice={penaltyInvoice}
        onSuccess={() => void fetchInvoices()}
      />
    </div>
  );
}
