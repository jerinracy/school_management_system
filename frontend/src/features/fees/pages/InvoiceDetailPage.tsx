import { useState, useEffect, useCallback } from "react";
import { useTranslation } from "react-i18next";
import { useParams, Link } from "react-router-dom";
import {
  ArrowLeft,
  FileText,
  CreditCard,
  Ban,
  Calendar,
  User,
  Printer,
  Wallet,
  CheckCircle,
  AlertCircle,
  Clock,
  ShieldAlert,
  Receipt,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { feesApi, type InvoiceItem, type PaymentItem } from "@/features/fees/api/feesApi";
import { ReceivePaymentModal, RemovePenaltyModal } from "@/features/fees/components/ReceivePaymentModal";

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

function formatLineDescription(desc: string) {
  if (!desc) return desc;
  return desc.replace(/\(M(\d{1,2})\/(\d{4})\)/g, (_, mStr: string, yStr: string) => {
    const mIdx = Number(mStr) - 1;
    const mName = MONTHS[mIdx];
    return mName ? `(${mName} ${yStr})` : `(M${mStr}/${yStr})`;
  });
}

export default function InvoiceDetailPage() {
  const { id } = useParams<{ id: string }>();
  const { t } = useTranslation();

  const [invoice, setInvoice] = useState<InvoiceItem | null>(null);
  const [payments, setPayments] = useState<PaymentItem[]>([]);
  const [loading, setLoading] = useState(true);

  const [isPayOpen, setIsPayOpen] = useState(false);
  const [isPenaltyOpen, setIsPenaltyOpen] = useState(false);
  const [isCancelModalOpen, setIsCancelModalOpen] = useState(false);
  const [cancelReason, setCancelReason] = useState("");
  const [isCancelling, setIsCancelling] = useState(false);

  const fetchInvoice = useCallback(async () => {
    if (!id) return;
    setLoading(true);
    try {
      const [invData, payRes] = await Promise.all([
        feesApi.getInvoice(id),
        feesApi.getPayments({ invoice: id }).catch(() => ({ results: [] })),
      ]);
      setInvoice(invData as InvoiceItem);
      setPayments(((payRes as { results?: PaymentItem[] }).results ?? []));
    } catch {
      // handled
    } finally {
      setLoading(false);
    }
  }, [id]);

  useEffect(() => {
    void fetchInvoice();
  }, [fetchInvoice]);

  const handleCancel = async () => {
    if (!id || !cancelReason.trim()) return;
    setIsCancelling(true);
    try {
      await feesApi.cancelInvoice(id, cancelReason);
      setIsCancelModalOpen(false);
      setCancelReason("");
      void fetchInvoice();
    } catch {
      // handled
    } finally {
      setIsCancelling(false);
    }
  };

  const getStatusBadge = (status: string) => {
    switch (status) {
      case "paid":
        return (
          <span className="inline-flex items-center gap-1 text-xs font-semibold px-3 py-1 rounded-full bg-emerald-100 text-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-400">
            <CheckCircle className="h-3.5 w-3.5" />
            {t("fees.statusPaid", "Paid")}
          </span>
        );
      case "partially_paid":
        return (
          <span className="inline-flex items-center gap-1 text-xs font-semibold px-3 py-1 rounded-full bg-blue-100 text-blue-800 dark:bg-blue-950/40 dark:text-blue-400">
            <Clock className="h-3.5 w-3.5" />
            {t("fees.statusPartial", "Partially Paid")}
          </span>
        );
      case "overdue":
        return (
          <span className="inline-flex items-center gap-1 text-xs font-semibold px-3 py-1 rounded-full bg-rose-100 text-rose-800 dark:bg-rose-950/40 dark:text-rose-400">
            <AlertCircle className="h-3.5 w-3.5" />
            {t("fees.statusOverdue", "Overdue")}
          </span>
        );
      case "cancelled":
        return (
          <span className="inline-flex items-center gap-1 text-xs font-semibold px-3 py-1 rounded-full bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-400">
            <Ban className="h-3.5 w-3.5" />
            {t("fees.statusCancelled", "Cancelled")}
          </span>
        );
      default:
        return (
          <span className="inline-flex items-center gap-1 text-xs font-semibold px-3 py-1 rounded-full bg-amber-100 text-amber-800 dark:bg-amber-950/40 dark:text-amber-400">
            <Clock className="h-3.5 w-3.5" />
            {t("fees.statusIssued", "Unpaid")}
          </span>
        );
    }
  };

  if (loading) {
    return (
      <div className="p-12 text-center text-slate-500">
        {t("common.loading", "Loading billing details...")}
      </div>
    );
  }

  if (!invoice) {
    return (
      <div className="p-12 text-center">
        <p className="text-slate-500">{t("fees.invoiceNotFound", "Billing record not found.")}</p>
        <Link to="/fees/invoices">
          <Button variant="outline" className="mt-4">
            {t("common.back", "Back to Student Dues")}
          </Button>
        </Link>
      </div>
    );
  }

  const totalPayable = Number(invoice.total_payable || 0);
  const paidAmount = Number(invoice.paid_amount || 0);
  const dueAmount = Number(invoice.due_amount || 0);
  const fineAmount = Number(invoice.fine_amount || 0);
  const fineWaived = Number(invoice.fine_waived_amount || 0);
  const paidPct = totalPayable > 0 ? Math.min(100, Math.round((paidAmount / totalPayable) * 100)) : 0;

  const billingPeriod = invoice.billing_month
    ? `${MONTHS[invoice.billing_month - 1]} ${invoice.billing_year || ""}`
    : invoice.title || invoice.invoice_type;

  const canPay = dueAmount > 0 && invoice.status !== "cancelled";
  const canRemovePenalty = fineAmount > 0 && invoice.status !== "paid" && invoice.status !== "cancelled";

  return (
    <div className="space-y-6 max-w-5xl mx-auto">
      {/* Top Bar */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 border-b border-slate-200 dark:border-slate-800 pb-4">
        <div className="flex items-start sm:items-center gap-3">
          <Link to="/fees/invoices" className="print:hidden">
            <Button variant="outline" size="icon" aria-label={t("common.back", "Back")}>
              <ArrowLeft className="h-4 w-4" />
            </Button>
          </Link>
          <div>
            <div className="flex flex-wrap items-center gap-2.5">
              <h1 className="text-xl font-bold tracking-tight text-slate-900 dark:text-slate-100 flex items-center gap-2">
                <FileText className="h-5 w-5 text-emerald-600 dark:text-emerald-400" />
                {billingPeriod}
              </h1>
              {getStatusBadge(invoice.status)}
            </div>
            <p className="text-xs text-slate-500 mt-0.5 font-mono">
              {invoice.invoice_number} • {invoice.session_name}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 print:hidden">
          {canPay && (
            <Button
              onClick={() => setIsPayOpen(true)}
              className="gap-2 bg-emerald-600 hover:bg-emerald-700 text-white shadow-sm"
            >
              <CreditCard className="h-4 w-4" />
              {t("fees.collectFee", "Receive Payment")}
            </Button>
          )}

          {canRemovePenalty && (
            <Button
              variant="outline"
              onClick={() => setIsPenaltyOpen(true)}
              className="gap-2 border-amber-200 text-amber-700 hover:bg-amber-50 dark:border-amber-800 dark:text-amber-300"
            >
              <ShieldAlert className="h-4 w-4" />
              {t("fees.removePenalty", "Remove Penalty")}
            </Button>
          )}

          <Button variant="outline" onClick={() => window.print()} className="gap-2">
            <Printer className="h-4 w-4" />
            {t("common.print", "Print")}
          </Button>

          {invoice.status !== "cancelled" && invoice.status !== "paid" && (
            <Button
              variant="outline"
              onClick={() => setIsCancelModalOpen(true)}
              className="gap-2 text-rose-600 hover:text-rose-700 hover:bg-rose-50"
            >
              <Ban className="h-4 w-4" />
              {t("fees.cancelInvoice", "Void")}
            </Button>
          )}
        </div>
      </div>

      {/* Status / Penalty Banners */}
      {invoice.status === "cancelled" && (
        <div className="p-4 rounded-xl border border-rose-200 dark:border-rose-900 bg-rose-50 dark:bg-rose-950/30 flex items-start gap-3">
          <Ban className="h-5 w-5 text-rose-600 dark:text-rose-400 shrink-0 mt-0.5" />
          <div className="text-xs">
            <p className="font-semibold text-rose-800 dark:text-rose-300">
              {t("fees.invoiceVoided", "This billing record has been cancelled / carried forward.")}
            </p>
            {invoice.cancellation_reason && (
              <p className="text-rose-700 dark:text-rose-400 mt-0.5">{invoice.cancellation_reason}</p>
            )}
          </div>
        </div>
      )}

      {fineWaived > 0 && (
        <div className="p-4 rounded-xl border border-emerald-200 dark:border-emerald-900 bg-emerald-50/70 dark:bg-emerald-950/30 flex items-start gap-3">
          <ShieldAlert className="h-5 w-5 text-emerald-600 dark:text-emerald-400 shrink-0 mt-0.5" />
          <div className="text-xs">
            <p className="font-semibold text-emerald-800 dark:text-emerald-300">
              Penalty Waived: ৳{formatMoney(fineWaived)}
            </p>
            {invoice.fine_waive_reason && (
              <p className="text-emerald-700 dark:text-emerald-400 mt-0.5">
                Reason: {invoice.fine_waive_reason}
              </p>
            )}
          </div>
        </div>
      )}

      {/* Overview Cards */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        {/* Student Card */}
        <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 shadow-sm flex items-start gap-3.5">
          <div className="p-2.5 rounded-xl bg-blue-50 dark:bg-blue-950/40 text-blue-600 dark:text-blue-400 shrink-0">
            <User className="h-5 w-5" />
          </div>
          <div className="min-w-0 space-y-1">
            <span className="text-xs font-medium text-slate-400 block">
              {t("students.student", "Student Information")}
            </span>
            <span className="font-bold text-sm text-slate-900 dark:text-slate-100 block truncate">
              {invoice.student_name}
            </span>
            <div className="text-xs text-slate-600 dark:text-slate-400 space-y-0.5">
              <p className="font-mono text-slate-500">ID: {invoice.student_code}</p>
              <p>
                {invoice.class_name || "—"}
                {invoice.section_name ? ` • ${invoice.section_name}` : ""}
                {invoice.roll_number ? ` • Roll ${invoice.roll_number}` : ""}
              </p>
            </div>
          </div>
        </div>

        {/* Timeline Card */}
        <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 shadow-sm flex items-start gap-3.5">
          <div className="p-2.5 rounded-xl bg-amber-50 dark:bg-amber-950/40 text-amber-600 dark:text-amber-400 shrink-0">
            <Calendar className="h-5 w-5" />
          </div>
          <div className="space-y-1">
            <span className="text-xs font-medium text-slate-400 block">
              {t("fees.dates", "Billing Timeline")}
            </span>
            <p className="text-sm font-semibold text-slate-900 dark:text-slate-100">{billingPeriod}</p>
            <div className="text-xs space-y-0.5">
              <p className="text-slate-600 dark:text-slate-400">
                {t("fees.issueDate", "Issued")}: <strong>{invoice.issue_date || "—"}</strong>
              </p>
              <p className={invoice.status === "overdue" ? "text-rose-600 dark:text-rose-400 font-medium" : "text-slate-600 dark:text-slate-400"}>
                {t("fees.dueDate", "Due Date")}: <strong>{invoice.due_date || "—"}</strong>
              </p>
              {invoice.paid_date && (
                <p className="text-emerald-600 dark:text-emerald-400">
                  {t("fees.paidDate", "Paid Date")}: <strong>{invoice.paid_date}</strong>
                </p>
              )}
            </div>
          </div>
        </div>

        {/* Balance Card */}
        <div className="p-4 rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 shadow-sm flex items-start gap-3.5">
          <div className="p-2.5 rounded-xl bg-emerald-50 dark:bg-emerald-950/40 text-emerald-600 dark:text-emerald-400 shrink-0">
            <Wallet className="h-5 w-5" />
          </div>
          <div className="flex-1 min-w-0 space-y-1.5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-slate-400">
                {t("fees.netDue", "Net Due Balance")}
              </span>
              <span className="text-[11px] font-mono text-slate-400">{paidPct}% paid</span>
            </div>
            <span
              className={`text-xl font-bold font-mono block ${
                dueAmount > 0 ? "text-rose-600 dark:text-rose-400" : "text-emerald-600 dark:text-emerald-400"
              }`}
            >
              ৳{formatMoney(dueAmount)}
            </span>
            <div className="w-full h-1.5 rounded-full bg-slate-100 dark:bg-slate-800 overflow-hidden">
              <div
                className="h-full bg-emerald-500 rounded-full transition-all"
                style={{ width: `${paidPct}%` }}
              />
            </div>
            <p className="text-[11px] text-slate-500 font-mono">
              Payable: ৳{formatMoney(totalPayable)} • Paid: ৳{formatMoney(paidAmount)}
            </p>
          </div>
        </div>
      </div>

      {/* Line Items Table */}
      <div className="border border-slate-200 dark:border-slate-800 rounded-xl bg-white dark:bg-slate-900 overflow-hidden shadow-sm">
        <div className="px-6 py-4 border-b border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-800/40 flex items-center justify-between">
          <h3 className="font-semibold text-slate-900 dark:text-slate-100 text-sm">
            {t("fees.lineItems", "Fee Breakdown & Arrears")}
          </h3>
          <span className="text-xs text-slate-400 font-mono">
            {(invoice.lines || []).length} item(s)
          </span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm text-left border-collapse">
            <thead className="bg-slate-50/50 dark:bg-slate-800/20 text-slate-500 border-b border-slate-200 dark:border-slate-800 text-xs font-semibold">
              <tr>
                <th className="py-3 px-4">{t("fees.feeHead", "Fee Head / Description")}</th>
                <th className="py-3 px-4 text-right">{t("fees.baseAmount", "Base (৳)")}</th>
                <th className="py-3 px-4 text-right">{t("fees.waiver", "Waiver (৳)")}</th>
                <th className="py-3 px-4 text-right">{t("fees.fine", "Penalty (৳)")}</th>
                <th className="py-3 px-4 text-right">{t("fees.payable", "Payable (৳)")}</th>
                <th className="py-3 px-4 text-right">{t("fees.paid", "Paid (৳)")}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
              {(invoice.lines || []).length === 0 ? (
                <tr>
                  <td colSpan={6} className="py-8 text-center text-slate-400 text-xs italic">
                    {t("fees.noLineItems", "No line items found for this billing record.")}
                  </td>
                </tr>
              ) : (
                invoice.lines?.map((line) => (
                  <tr key={line.id} className="hover:bg-slate-50/50 dark:hover:bg-slate-800/30">
                    <td className="py-3.5 px-4">
                      <div className="flex items-center gap-2">
                        <span className="font-semibold text-slate-800 dark:text-slate-200">
                          {line.fee_head_name}
                        </span>
                        <span className="font-mono text-[11px] px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-slate-500">
                          {line.fee_head_code}
                        </span>
                      </div>
                      {line.description && (
                        <span className="text-xs text-slate-500 block mt-0.5">
                          {formatLineDescription(line.description)}
                        </span>
                      )}
                    </td>
                    <td className="py-3.5 px-4 text-right font-mono">৳{formatMoney(line.amount)}</td>
                    <td className="py-3.5 px-4 text-right font-mono text-emerald-600 dark:text-emerald-400">
                      {Number(line.waiver_amount) > 0 ? `-৳${formatMoney(line.waiver_amount)}` : "—"}
                    </td>
                    <td className="py-3.5 px-4 text-right font-mono text-rose-600 dark:text-rose-400">
                      {Number(line.fine_amount) > 0 ? `+৳${formatMoney(line.fine_amount)}` : "—"}
                    </td>
                    <td className="py-3.5 px-4 text-right font-mono font-bold text-slate-900 dark:text-slate-100">
                      ৳{formatMoney(line.payable_amount)}
                    </td>
                    <td className="py-3.5 px-4 text-right font-mono text-emerald-700 dark:text-emerald-400 font-semibold">
                      ৳{formatMoney(line.paid_amount)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
            <tfoot className="border-t-2 border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800/40 text-xs font-bold">
              <tr>
                <td className="py-3.5 px-4 uppercase">{t("fees.netSummary", "Net Summary")}</td>
                <td className="py-3.5 px-4 text-right font-mono">৳{formatMoney(invoice.subtotal_amount)}</td>
                <td className="py-3.5 px-4 text-right font-mono text-emerald-600 dark:text-emerald-400">
                  -৳{formatMoney(invoice.waiver_amount)}
                </td>
                <td className="py-3.5 px-4 text-right font-mono text-rose-600 dark:text-rose-400">
                  +৳{formatMoney(invoice.fine_amount)}
                </td>
                <td className="py-3.5 px-4 text-right font-mono text-slate-900 dark:text-slate-100 text-sm">
                  ৳{formatMoney(invoice.total_payable)}
                </td>
                <td className="py-3.5 px-4 text-right font-mono text-emerald-700 dark:text-emerald-400 text-sm">
                  ৳{formatMoney(invoice.paid_amount)}
                </td>
              </tr>
            </tfoot>
          </table>
        </div>
      </div>

      {/* Payment History */}
      <div className="border border-slate-200 dark:border-slate-800 rounded-xl bg-white dark:bg-slate-900 overflow-hidden shadow-sm">
        <div className="px-6 py-4 border-b border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-800/40 flex items-center justify-between">
          <h3 className="font-semibold text-slate-900 dark:text-slate-100 text-sm flex items-center gap-2">
            <Receipt className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
            {t("fees.paymentHistory", "Payment History")}
          </h3>
          <span className="text-xs text-slate-400 font-mono">{payments.length} payment(s)</span>
        </div>

        {payments.length === 0 ? (
          <div className="py-8 text-center text-xs text-slate-400">
            {t("fees.noPaymentsRecorded", "No payments recorded for this billing record yet.")}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm text-left border-collapse">
              <thead className="bg-slate-50/50 dark:bg-slate-800/20 text-slate-500 border-b border-slate-200 dark:border-slate-800 text-xs font-semibold">
                <tr>
                  <th className="py-3 px-4">{t("fees.receiptNo", "Receipt / Ref")}</th>
                  <th className="py-3 px-4">{t("fees.method", "Method")}</th>
                  <th className="py-3 px-4">{t("fees.details", "Bank / Transaction Details")}</th>
                  <th className="py-3 px-4">{t("common.date", "Date")}</th>
                  <th className="py-3 px-4 text-right">{t("fees.amount", "Amount")}</th>
                  <th className="py-3 px-4 text-center">{t("common.status", "Status")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {payments.map((pay) => (
                  <tr key={pay.id}>
                    <td className="py-3 px-4 font-mono text-xs text-slate-700 dark:text-slate-300">
                      {pay.receipt_number || pay.transaction_id || pay.id.slice(0, 8)}
                    </td>
                    <td className="py-3 px-4 text-xs">
                      <span className="font-medium capitalize text-slate-800 dark:text-slate-200">
                        {pay.display_channel || pay.payment_method}
                      </span>
                    </td>
                    <td className="py-3 px-4 text-xs text-slate-500">
                      {pay.bank_name ? (
                        <span>
                          {pay.bank_name}
                          {pay.branch_name ? ` (${pay.branch_name})` : ""}
                          {pay.bank_receipt_number ? ` • Slip: ${pay.bank_receipt_number}` : ""}
                        </span>
                      ) : (
                        <span>{pay.transaction_id || pay.notes || "—"}</span>
                      )}
                    </td>
                    <td className="py-3 px-4 text-xs text-slate-500">
                      {pay.payment_date?.slice(0, 10) || "—"}
                    </td>
                    <td className="py-3 px-4 text-right font-mono font-semibold text-emerald-600 dark:text-emerald-400">
                      ৳{formatMoney(pay.amount)}
                    </td>
                    <td className="py-3 px-4 text-center">
                      <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold bg-emerald-100 text-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-400 capitalize">
                        {pay.status}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Modals */}
      <ReceivePaymentModal
        open={isPayOpen}
        onOpenChange={setIsPayOpen}
        invoice={invoice}
        onSuccess={() => void fetchInvoice()}
      />

      <RemovePenaltyModal
        open={isPenaltyOpen}
        onOpenChange={setIsPenaltyOpen}
        invoice={invoice}
        onSuccess={() => void fetchInvoice()}
      />

      {/* Cancel Modal */}
      <Dialog open={isCancelModalOpen} onOpenChange={setIsCancelModalOpen}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>{t("fees.cancelInvoiceTitle", "Cancel Billing Record")}</DialogTitle>
          </DialogHeader>
          <div className="space-y-3 py-2">
            <p className="text-xs text-slate-500">
              {t(
                "fees.cancelInvoiceWarning",
                "Cancelling will void any pending dues on this billing record. Please provide a formal justification."
              )}
            </p>
            <Input
              placeholder={t("fees.cancellationReason", "Reason for cancellation...")}
              value={cancelReason}
              onChange={(e) => setCancelReason(e.target.value)}
            />
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setIsCancelModalOpen(false)}>
              {t("common.back", "Back")}
            </Button>
            <Button
              onClick={() => {
                void handleCancel();
              }}
              disabled={isCancelling || !cancelReason.trim()}
              className="bg-rose-600 hover:bg-rose-700 text-white"
            >
              {isCancelling ? t("common.cancelling", "Cancelling...") : t("fees.confirmCancel", "Confirm Void")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
