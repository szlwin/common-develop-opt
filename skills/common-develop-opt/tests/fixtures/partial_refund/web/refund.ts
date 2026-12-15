type RefundStatus = "NONE" | "PARTIAL" | "FULL";
const labels = { NONE: "未退款", PARTIAL: "部分退款", FULL: "已全额退款" };
export function refundSummary(order: { refundStatus: RefundStatus; remainingCents: number }) {
  return labels[order.refundStatus] + "，剩余可退 " + (order.remainingCents / 100).toFixed(2) + " 元";
}
