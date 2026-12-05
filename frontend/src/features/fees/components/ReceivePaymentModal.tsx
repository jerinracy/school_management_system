import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  Banknote,
  Building2,
  Calendar,
  CheckCircle2,
  CreditCard,
  FileText,
  Receipt,
  Search,
  ShieldAlert,
  Smartphone,
  User,
  X,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { feesApi, type InvoiceItem } from "@/features/fees/api/feesApi";
import { apiClient } from "@/lib/api-client";

interface StudentLookupItem {
  id: string;
  student_id: string;
  name_en: string;
  roll_number?: string | number | null;
  roll_no?: string | number | null;
  class_name?: string;
  section_name?: string;
  active_enrollment?: {
    roll_no?: string | number | null;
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

const PAYMENT_METHODS = [
  { id: "bank", label: "Bank Deposit", icon: Building2 },
  { id: "cash", label: "Cash", icon: Banknote },
  { id: "bkash", label: "bKash", icon: Smartphone },
  { id: "nagad", label: "Nagad", icon: Smartphone },
  { id: "rocket", label: "Rocket", icon: Smartphone },
  { id: "card", label: "Card / POS", icon: CreditCard },
] as const;

interface ReceivePaymentModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  invoice?: InvoiceItem | null;
  onSuccess: () => void;
}

export function ReceivePaymentModal({
  open,
  onOpenChange,
  invoice,
  onSuccess,
}: ReceivePaymentModalProps) {
  const { t } = useTranslation();

  const [studentSearch, setStudentSearch] = useState("");
  const [students, setStudents] = useState<StudentLookupItem[]>([]);
  const [searchingStudents, setSearchingStudents] = useState(false);
  const [selectedStudent, setSelectedStudent] = useState<StudentLookupItem | null>(null);
  const [studentInvoices, setStudentInvoices] = useState<InvoiceItem[]>([]);
  const [selectedInvoiceId, setSelectedInvoiceId] = useState<string>("");

  const [paymentMethod, setPaymentMethod] = useState<string>("bank");
  const [month, setMonth] = useState<string>(String(new Date().getMonth() + 1));
  const [paymentDate, setPaymentDate] = useState<string>(new Date().toISOString().slice(0, 10));
  const [amount, setAmount] = useState<string>("");
  const [bankName, setBankName] = useState<string>("");
  const [branchName, setBranchName] = useState<string>("");
  const [bankReceiptNumber, setBankReceiptNumber] = useState<string>("");
  const [paidByName, setPaidByName] = useState<string>("");
  const [notes, setNotes] = useState<string>("");

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setPaymentMethod("bank");
    setPaymentDate(new Date().toISOString().slice(0, 10));
    setBankName("");
    setBranchName("");
    setBankReceiptNumber("");
    setPaidByName("");
    setNotes("");

    if (invoice) {
      setSelectedStudent({
        id: invoice.student,
        student_id: invoice.student_code,
        name_en: invoice.student_name,
        roll_number: invoice.roll_number,
        class_name: invoice.class_name,
        section_name: invoice.section_name,
      });
      setSelectedInvoiceId(invoice.id);
      setStudentInvoices([invoice]);
      setMonth(invoice.billing_month ? String(invoice.billing_month) : String(new Date().getMonth() + 1));
      setAmount(Number(invoice.due_amount).toFixed(2));
    } else {
      setSelectedStudent(null);
      setSelectedInvoiceId("");
      setStudentInvoices([]);
      setStudentSearch("");
      setAmount("");
    }
  }, [open, invoice]);

  useEffect(() => {
    if (!open || invoice) return;
    const timer = setTimeout(() => {
      if (!studentSearch.trim()) {
        setStudents([]);
        return;
      }
      void (async () => {
        setSearchingStudents(true);
        try {
          const res = await apiClient.GET("/api/v1/students/", {
            params: { query: { search: studentSearch.trim(), page_size: 10 } } as never,
          });
          const data = (res as { data?: { results?: StudentLookupItem[] } }).data;
          setStudents(data?.results ?? []);
        } catch {
          setStudents([]);
        } finally {
          setSearchingStudents(false);
        }
      })();
    }, 250);
    return () => clearTimeout(timer);
  }, [studentSearch, open, invoice]);

  const handleSelectStudent = async (stu: StudentLookupItem) => {
    setSelectedStudent(stu);
    setStudents([]);
    setStudentSearch("");
    try {
      const res = await feesApi.getInvoices({ student: stu.id, auto_sync: true, status: "unpaid" });
      const list = ((res as { results?: InvoiceItem[] }).results ?? []);
      setStudentInvoices(list);
      const first = list[0];
      if (first) {
        setSelectedInvoiceId(first.id);
        setAmount(Number(first.due_amount).toFixed(2));
        if (first.billing_month) setMonth(String(first.billing_month));
      } else {
        setSelectedInvoiceId("");
        setAmount("");
      }
    } catch {
      setStudentInvoices([]);
    }
  };

  const activeInvoice =
    invoice || studentInvoices.find((i) => i.id === selectedInvoiceId) || null;
  const dueNumeric = activeInvoice ? Number(activeInvoice.due_amount || 0) : 0;
  const enteredAmountNumeric = Number(amount || 0);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedStudent) {
      setError(t("fees.selectStudentRequired", "Please select a student first."));
      return;
    }
    if (!enteredAmountNumeric || enteredAmountNumeric <= 0) {
      setError(t("fees.validAmountRequired", "Please enter a valid payment amount."));
      return;
    }
    if (paymentMethod === "bank" && (!bankName.trim() || !bankReceiptNumber.trim())) {
      setError(
        t(
          "fees.bankDetailsRequired",
          "Bank Name and Bank Receipt Number are required for Bank payments."
        )
      );
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      const monthLabel = MONTHS[Number(month) - 1] || `Month ${month}`;
      const defaultNote =
        paymentMethod === "bank"
          ? `Bank deposit (${bankName.trim()} - ${bankReceiptNumber.trim()}) for ${monthLabel}`
          : `Counter ${paymentMethod} payment for ${monthLabel}`;

      await feesApi.recordCounterPayment({
        student_id: selectedStudent.id,
        invoice_id: selectedInvoiceId || null,
        amount: enteredAmountNumeric.toFixed(2),
        payment_method: paymentMethod,
        bank_name: bankName.trim(),
        branch_name: branchName.trim(),
        bank_receipt_number: bankReceiptNumber.trim(),
        paid_by_name: paidByName.trim(),
        payment_date: paymentDate || null,
        notes: notes.trim() || defaultNote,
        reason: notes.trim() || defaultNote,
      } as never);
      onOpenChange(false);
      onSuccess();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to record payment");
    } finally {
      setSubmitting(false);
    }
  };

  const resolvedClass =
    selectedStudent?.class_name || selectedStudent?.active_enrollment?.class_name || "—";
  const resolvedSection =
    selectedStudent?.section_name || selectedStudent?.active_enrollment?.section_name || "—";
  const resolvedRoll =
    selectedStudent?.roll_number ??
    selectedStudent?.roll_no ??
    selectedStudent?.active_enrollment?.roll_no ??
    "—";

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl max-h-[90vh] overflow-y-auto p-0 gap-0">
        {/* Header */}
        <DialogHeader className="px-6 py-4 border-b border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-900/70">
          <DialogTitle className="flex items-center gap-2.5 text-lg">
            <div className="p-2 rounded-lg bg-emerald-100 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-400">
              <Receipt className="h-5 w-5" />
            </div>
            <span className="font-bold text-slate-900 dark:text-slate-100">
              {t("fees.receiveStudentPayment", "Receive Student Payment")}
            </span>
          </DialogTitle>
        </DialogHeader>

        <form onSubmit={(e) => void handleSubmit(e)} className="px-6 py-5 space-y-5">
          {error && (
            <div className="p-3 rounded-lg bg-rose-50 dark:bg-rose-950/30 border border-rose-200 dark:border-rose-900 text-xs font-medium text-rose-700 dark:text-rose-300">
              {error}
            </div>
          )}

          {/* Section 1: Student Selection & Summary */}
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold uppercase tracking-wider text-slate-500 flex items-center gap-1.5">
                <User className="h-3.5 w-3.5" />
                {t("fees.studentInformation", "Student Information")}
              </span>
              {!invoice && selectedStudent && (
                <button
                  type="button"
                  onClick={() => {
                    setSelectedStudent(null);
                    setStudentInvoices([]);
                    setSelectedInvoiceId("");
                    setAmount("");
                  }}
                  className="text-xs text-slate-500 hover:text-rose-600 inline-flex items-center gap-1"
                >
                  <X className="h-3 w-3" />
                  {t("fees.changeStudent", "Change Student")}
                </button>
              )}
            </div>

            {!invoice && !selectedStudent && (
              <div className="relative">
                <Search className="absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
                <Input
                  value={studentSearch}
                  onChange={(e) => setStudentSearch(e.target.value)}
                  placeholder={t(
                    "fees.searchStudentPlaceholder",
                    "Search by student name, ID, or phone..."
                  )}
                  className="pl-9 h-10"
                />
                {(students.length > 0 || searchingStudents) && (
                  <div className="absolute z-50 w-full mt-1 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-lg shadow-xl max-h-56 overflow-y-auto divide-y divide-slate-100 dark:divide-slate-800">
                    {searchingStudents ? (
                      <div className="px-3 py-2.5 text-xs text-slate-400">Searching...</div>
                    ) : (
                      students.map((stu) => (
                        <button
                          type="button"
                          key={stu.id}
                          onClick={() => void handleSelectStudent(stu)}
                          className="w-full text-left px-3.5 py-2.5 text-xs hover:bg-emerald-50/60 dark:hover:bg-slate-800 flex items-center justify-between transition-colors"
                        >
                          <div>
                            <span className="font-semibold text-slate-900 dark:text-slate-100 block">
                              {stu.name_en}
                            </span>
                            <span className="text-[11px] text-slate-500">
                              {stu.active_enrollment?.class_name || stu.class_name || "—"}
                              {stu.active_enrollment?.section_name || stu.section_name
                                ? ` • ${stu.active_enrollment?.section_name || stu.section_name}`
                                : ""}
                              {stu.active_enrollment?.roll_no ? ` • Roll ${stu.active_enrollment.roll_no}` : ""}
                            </span>
                          </div>
                          <span className="font-mono text-xs px-2 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300">
                            {stu.student_id}
                          </span>
                        </button>
                      ))
                    )}
                  </div>
                )}
              </div>
            )}

            {selectedStudent && (
              <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-slate-50/80 dark:bg-slate-800/40 p-3.5 space-y-3">
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                  <div>
                    <span className="text-slate-400 block text-[11px]">{t("students.name", "Student Name")}</span>
                    <span className="font-bold text-slate-900 dark:text-slate-100">
                      {selectedStudent.name_en}
                    </span>
                  </div>
                  <div>
                    <span className="text-slate-400 block text-[11px]">{t("students.studentId", "Student ID")}</span>
                    <span className="font-mono font-semibold text-slate-800 dark:text-slate-200">
                      {selectedStudent.student_id}
                    </span>
                  </div>
                  <div>
                    <span className="text-slate-400 block text-[11px]">{t("academics.class", "Class & Roll")}</span>
                    <span className="font-semibold text-slate-800 dark:text-slate-200">
                      {resolvedClass} {resolvedRoll !== "—" ? `(Roll #${resolvedRoll})` : ""}
                    </span>
                  </div>
                  <div>
                    <span className="text-slate-400 block text-[11px]">{t("academics.section", "Section")}</span>
                    <span className="font-semibold text-slate-800 dark:text-slate-200">
                      {resolvedSection}
                    </span>
                  </div>
                </div>

                {activeInvoice && (
                  <div className="pt-2.5 border-t border-slate-200 dark:border-slate-700/70 grid grid-cols-3 gap-2 text-xs">
                    <div className="bg-white dark:bg-slate-900 rounded-lg px-2.5 py-1.5 border border-slate-200/80 dark:border-slate-700/60">
                      <span className="text-[10px] text-slate-400 block">Penalty / Fine</span>
                      <span className="font-mono font-semibold text-amber-600">
                        ৳{Number(activeInvoice.fine_amount || 0).toFixed(2)}
                      </span>
                    </div>
                    <div className="bg-white dark:bg-slate-900 rounded-lg px-2.5 py-1.5 border border-slate-200/80 dark:border-slate-700/60">
                      <span className="text-[10px] text-slate-400 block">Already Paid</span>
                      <span className="font-mono font-semibold text-emerald-600">
                        ৳{Number(activeInvoice.paid_amount || 0).toFixed(2)}
                      </span>
                    </div>
                    <div className="bg-rose-50 dark:bg-rose-950/30 rounded-lg px-2.5 py-1.5 border border-rose-200 dark:border-rose-900">
                      <span className="text-[10px] text-rose-500 block">Current Due</span>
                      <span className="font-mono font-bold text-rose-600 dark:text-rose-400">
                        ৳{dueNumeric.toFixed(2)}
                      </span>
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Section 2: Payment Method Pills */}
          <div className="space-y-2">
            <label className="text-xs font-bold uppercase tracking-wider text-slate-500 block">
              {t("fees.paymentMethod", "Payment Method")}
            </label>
            <div className="grid grid-cols-3 sm:grid-cols-6 gap-2">
              {PAYMENT_METHODS.map((m) => {
                const Icon = m.icon;
                const active = paymentMethod === m.id;
                return (
                  <button
                    key={m.id}
                    type="button"
                    onClick={() => setPaymentMethod(m.id)}
                    className={`flex flex-col items-center justify-center gap-1 py-2.5 px-2 rounded-xl border text-xs font-semibold transition-all ${
                      active
                        ? "border-emerald-600 bg-emerald-50 text-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-300 shadow-xs"
                        : "border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-400 hover:bg-slate-50 dark:hover:bg-slate-800/60"
                    }`}
                  >
                    <Icon className="h-4 w-4" />
                    <span className="truncate w-full text-center text-[11px]">{m.label}</span>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Section 3: Month, Date, Amount */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div className="space-y-1">
              <label className="text-xs font-semibold text-slate-600 dark:text-slate-300 flex items-center gap-1">
                <Calendar className="h-3.5 w-3.5 text-slate-400" />
                {t("fees.month", "Month")}
              </label>
              <select
                value={month}
                onChange={(e) => setMonth(e.target.value)}
                className="w-full h-10 px-3 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm"
              >
                {MONTHS.map((m, idx) => (
                  <option key={m} value={String(idx + 1)}>
                    {m}
                  </option>
                ))}
              </select>
            </div>

            <div className="space-y-1">
              <label className="text-xs font-semibold text-slate-600 dark:text-slate-300">
                {t("common.date", "Payment Date")}
              </label>
              <Input
                type="date"
                value={paymentDate}
                onChange={(e) => setPaymentDate(e.target.value)}
                className="h-10 rounded-lg"
                required
              />
            </div>

            <div className="space-y-1">
              <div className="flex items-center justify-between">
                <label className="text-xs font-semibold text-slate-600 dark:text-slate-300">
                  {t("fees.amount", "Amount (BDT)")} *
                </label>
                {activeInvoice && dueNumeric > 0 && (
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => setAmount(dueNumeric.toFixed(2))}
                      className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-700 hover:bg-emerald-200 dark:bg-emerald-950/60 dark:text-emerald-300"
                    >
                      Full
                    </button>
                    <button
                      type="button"
                      onClick={() => setAmount((dueNumeric / 2).toFixed(2))}
                      className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-slate-100 text-slate-600 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-300"
                    >
                      50%
                    </button>
                  </div>
                )}
              </div>
              <Input
                type="number"
                step="0.01"
                min="0.01"
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
                placeholder="0.00"
                className="h-10 rounded-lg font-mono font-bold text-base"
                required
              />
            </div>
          </div>

          {/* Section 4: Bank Receipt Details */}
          {paymentMethod === "bank" && (
            <div className="p-4 rounded-xl border border-blue-200 dark:border-blue-900 bg-blue-50/40 dark:bg-blue-950/20 space-y-3">
              <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-blue-700 dark:text-blue-300">
                <Building2 className="h-4 w-4" />
                {t("fees.bankReceiptDetails", "Bank Receipt Details")}
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="space-y-1">
                  <label className="text-xs font-medium text-slate-700 dark:text-slate-300">
                    {t("fees.bankName", "Bank Name")} *
                  </label>
                  <Input
                    value={bankName}
                    onChange={(e) => setBankName(e.target.value)}
                    placeholder="e.g. Dutch-Bangla Bank"
                    className="bg-white dark:bg-slate-900"
                    required
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-xs font-medium text-slate-700 dark:text-slate-300">
                    {t("fees.branchName", "Branch Name")}
                  </label>
                  <Input
                    value={branchName}
                    onChange={(e) => setBranchName(e.target.value)}
                    placeholder="e.g. Motijheel Branch"
                    className="bg-white dark:bg-slate-900"
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-xs font-medium text-slate-700 dark:text-slate-300">
                    {t("fees.bankReceiptNumber", "Bank Receipt Number")} *
                  </label>
                  <Input
                    value={bankReceiptNumber}
                    onChange={(e) => setBankReceiptNumber(e.target.value)}
                    placeholder="e.g. DBBL-2026-0091"
                    className="bg-white dark:bg-slate-900 font-mono"
                    required
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-xs font-medium text-slate-700 dark:text-slate-300">
                    {t("fees.paidByName", "Paid By Name")}
                  </label>
                  <Input
                    value={paidByName}
                    onChange={(e) => setPaidByName(e.target.value)}
                    placeholder="Guardian / Depositor name"
                    className="bg-white dark:bg-slate-900"
                  />
                </div>
              </div>
            </div>
          )}

          {/* Section 5: Notes */}
          <div className="space-y-1">
            <label className="text-xs font-semibold text-slate-600 dark:text-slate-300 flex items-center gap-1">
              <FileText className="h-3.5 w-3.5 text-slate-400" />
              {t("common.notes", "Remarks / Notes (optional)")}
            </label>
            <Input
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder={t("fees.paymentNotesPlaceholder", "Optional remarks or deposit reference...")}
              className="h-9"
            />
          </div>

          <DialogFooter className="pt-3 border-t border-slate-200 dark:border-slate-800">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              {t("common.cancel", "Cancel")}
            </Button>
            <Button
              type="submit"
              disabled={submitting || !selectedStudent}
              className="gap-2 bg-emerald-600 hover:bg-emerald-700 text-white px-5"
            >
              <CheckCircle2 className="h-4 w-4" />
              {submitting
                ? t("common.processing", "Processing...")
                : t("fees.confirmPayment", "Confirm Payment")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

interface RemovePenaltyModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  invoice: InvoiceItem | null;
  onSuccess: () => void;
}

export function RemovePenaltyModal({
  open,
  onOpenChange,
  invoice,
  onSuccess,
}: RemovePenaltyModalProps) {
  const { t } = useTranslation();
  const [reason, setReason] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setReason("");
      setError(null);
    }
  }, [open]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!invoice) return;
    if (!reason.trim()) {
      setError(t("fees.penaltyNoteRequired", "A mandatory note is required to remove penalty."));
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      await feesApi.waiveFine(invoice.id, reason.trim());
      onOpenChange(false);
      onSuccess();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to remove penalty");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-amber-600">
            <ShieldAlert className="h-5 w-5" />
            {t("fees.removePenalty", "Remove Penalty")}
          </DialogTitle>
        </DialogHeader>

        {invoice && (
          <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4 py-2">
            {error && (
              <div className="p-3 rounded-lg bg-rose-50 dark:bg-rose-950/30 border border-rose-200 dark:border-rose-900 text-xs text-rose-700 dark:text-rose-300">
                {error}
              </div>
            )}

            <div className="p-3 rounded-lg bg-slate-50 dark:bg-slate-800/60 text-xs space-y-1.5 border border-slate-200 dark:border-slate-800">
              <div className="flex justify-between">
                <span className="text-slate-500">{t("fees.invoiceNo", "Invoice #")}</span>
                <span className="font-mono font-semibold">{invoice.invoice_number}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-500">{t("students.student", "Student")}</span>
                <span className="font-semibold">{invoice.student_name}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-500">{t("fees.currentPenalty", "Current Penalty")}</span>
                <span className="font-mono font-bold text-rose-600">
                  ৳{Number(invoice.fine_amount).toFixed(2)}
                </span>
              </div>
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-semibold text-slate-700 dark:text-slate-300">
                {t("fees.mandatoryNote", "Mandatory Note / Reason")} *
              </label>
              <textarea
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                rows={3}
                required
                placeholder={t(
                  "fees.penaltyNotePlaceholder",
                  "Explain why the late penalty is being removed..."
                )}
                className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm"
              />
            </div>

            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
                {t("common.cancel", "Cancel")}
              </Button>
              <Button
                type="submit"
                disabled={submitting || !reason.trim()}
                className="bg-amber-600 hover:bg-amber-700 text-white"
              >
                {submitting
                  ? t("common.processing", "Processing...")
                  : t("fees.confirmRemovePenalty", "Confirm Remove Penalty")}
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}
