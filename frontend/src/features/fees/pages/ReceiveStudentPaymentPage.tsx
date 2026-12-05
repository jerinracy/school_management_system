import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Building2, CreditCard, Globe, Plus, Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { feesApi, type PaymentItem } from "@/features/fees/api/feesApi";
import { ReceivePaymentModal } from "@/features/fees/components/ReceivePaymentModal";
import { usePermission } from "@/features/auth/permissions";

export default function ReceiveStudentPaymentPage() {
  const { t } = useTranslation();
  const canCollect = usePermission("fees.collect_payment");

  const [payments, setPayments] = useState<PaymentItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [channel, setChannel] = useState<string>("online_or_bank");
  const [isModalOpen, setIsModalOpen] = useState(false);

  const fetchPayments = useCallback(async () => {
    setLoading(true);
    try {
      const res = await feesApi.getPayments({
        channel,
        search: search.trim() || undefined,
      });
      setPayments(((res as { results?: PaymentItem[] }).results ?? []));
    } catch {
      setPayments([]);
    } finally {
      setLoading(false);
    }
  }, [channel, search]);

  useEffect(() => {
    void fetchPayments();
  }, [fetchPayments]);

  const getChannelBadge = (p: PaymentItem) => {
    const label = p.display_channel || p.payment_method;
    if (label === "Online") {
      return (
        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-medium bg-indigo-50 text-indigo-700 dark:bg-indigo-950/50 dark:text-indigo-300">
          <Globe className="h-3 w-3" />
          {t("fees.channelOnline", "Online")}
        </span>
      );
    }
    return (
      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-medium bg-emerald-50 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-300">
        <Building2 className="h-3 w-3" />
        {t("fees.channelBank", "Bank")}
      </span>
    );
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 border-b border-slate-200 dark:border-slate-800 pb-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-slate-100 flex items-center gap-2">
            <CreditCard className="h-6 w-6 text-emerald-600 dark:text-emerald-400" />
            {t("fees.receiveStudentPayment", "Receive Student Payment")}
          </h1>
          <p className="text-sm text-slate-500">
            {t(
              "fees.receiveStudentPaymentSubtitle",
              "View all Online (Mobile App / SSLCommerz) and Bank student payments, or record a manual Bank receipt."
            )}
          </p>
        </div>

        {canCollect && (
          <Button
            onClick={() => setIsModalOpen(true)}
            className="gap-2 bg-emerald-600 hover:bg-emerald-700 text-white"
          >
            <Plus className="h-4 w-4" />
            {t("fees.receivePaymentBtn", "Receive Payment")}
          </Button>
        )}
      </div>

      {/* Filters */}
      <div className="flex flex-col sm:flex-row items-center justify-between gap-3">
        <div className="relative flex-1 max-w-sm w-full">
          <Search className="absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
          <Input
            placeholder={t("fees.searchPaymentPlaceholder", "Search student, receipt #, or TrxID...")}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="pl-9 bg-white dark:bg-slate-900"
          />
        </div>

        <select
          value={channel}
          onChange={(e) => setChannel(e.target.value)}
          className="h-10 px-3 rounded-md border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm w-full sm:w-52"
        >
          <option value="online_or_bank">{t("fees.allOnlineAndBank", "All Online & Bank")}</option>
          <option value="online">{t("fees.channelOnlineOnly", "Online Only (App / Gateway)")}</option>
          <option value="bank">{t("fees.channelBankOnly", "Bank Only")}</option>
        </select>
      </div>

      {/* Payments Table */}
      <div className="border border-slate-200 dark:border-slate-800 rounded-xl bg-white dark:bg-slate-900 overflow-hidden shadow-sm">
        <div className="overflow-x-auto">
          <table className="w-full text-sm text-left border-collapse">
            <thead className="bg-slate-50 dark:bg-slate-800/50 text-slate-500 border-b border-slate-200 dark:border-slate-800 text-xs font-semibold">
              <tr>
                <th className="py-3 px-4">{t("common.date", "Date")}</th>
                <th className="py-3 px-4">{t("students.student", "Student")}</th>
                <th className="py-3 px-4">{t("academics.classSection", "Class / Section")}</th>
                <th className="py-3 px-4">{t("fees.monthInvoice", "Month / Invoice")}</th>
                <th className="py-3 px-4">{t("fees.paymentMethod", "Method")}</th>
                <th className="py-3 px-4">{t("fees.bankOrTrxDetails", "Bank / Receipt / TrxID")}</th>
                <th className="py-3 px-4 text-right">{t("fees.amount", "Amount")}</th>
                <th className="py-3 px-4 text-center">{t("common.status", "Status")}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
              {loading ? (
                <tr>
                  <td colSpan={8} className="py-8 text-center text-slate-500">
                    {t("common.loading", "Loading payments...")}
                  </td>
                </tr>
              ) : payments.length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-12 text-center text-slate-500">
                    {t("fees.noOnlineBankPayments", "No Online or Bank payments found.")}
                  </td>
                </tr>
              ) : (
                payments.map((p) => (
                  <tr
                    key={p.id}
                    className="hover:bg-slate-50/50 dark:hover:bg-slate-800/50 transition-colors"
                  >
                    <td className="py-3 px-4 text-xs font-mono text-slate-600 dark:text-slate-400">
                      {new Date(p.payment_date).toLocaleDateString()}
                    </td>
                    <td className="py-3 px-4">
                      <span className="font-semibold text-slate-800 dark:text-slate-200 block">
                        {p.student_name_en}
                      </span>
                      <span className="font-mono text-xs text-slate-400">
                        {p.student_code || "—"} {p.roll_number ? `• Roll ${p.roll_number}` : ""}
                      </span>
                    </td>
                    <td className="py-3 px-4 text-xs text-slate-600 dark:text-slate-400">
                      {p.class_name || "—"} {p.section_name ? `/ ${p.section_name}` : ""}
                    </td>
                    <td className="py-3 px-4 text-xs">
                      <span className="font-mono block text-slate-700 dark:text-slate-300">
                        {p.invoice_number || "—"}
                      </span>
                      {p.billing_month && (
                        <span className="text-slate-400">
                          Month {p.billing_month}/{p.billing_year}
                        </span>
                      )}
                    </td>
                    <td className="py-3 px-4">{getChannelBadge(p)}</td>
                    <td className="py-3 px-4 text-xs text-slate-600 dark:text-slate-400">
                      {p.bank_name ? (
                        <div>
                          <span className="font-medium text-slate-800 dark:text-slate-200">
                            {p.bank_name}
                            {p.branch_name ? ` (${p.branch_name})` : ""}
                          </span>
                          <span className="block font-mono text-slate-400">
                            Receipt: {p.bank_receipt_number || p.transaction_id || "—"}
                          </span>
                          {p.paid_by_name && (
                            <span className="block text-slate-400">By: {p.paid_by_name}</span>
                          )}
                        </div>
                      ) : (
                        <span className="font-mono">{p.transaction_id || "—"}</span>
                      )}
                    </td>
                    <td className="py-3 px-4 text-right font-mono font-semibold text-emerald-600 dark:text-emerald-400">
                      ৳{Number(p.amount).toFixed(2)}
                    </td>
                    <td className="py-3 px-4 text-center">
                      <span className="px-2 py-0.5 rounded-full text-xs font-medium bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300">
                        {p.status}
                      </span>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      <ReceivePaymentModal
        open={isModalOpen}
        onOpenChange={setIsModalOpen}
        onSuccess={() => void fetchPayments()}
      />
    </div>
  );
}
