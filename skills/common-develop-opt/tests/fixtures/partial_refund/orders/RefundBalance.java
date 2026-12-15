record RefundBalance(long paidCents, long refundedCents) {
    long remainingCents() {
        return paidCents - refundedCents;
    }

    RefundStatus status() {
        if (refundedCents == 0) return RefundStatus.NONE;
        return remainingCents() == 0 ? RefundStatus.FULL : RefundStatus.PARTIAL;
    }

    RefundBalance credit(long cents) {
        if (cents <= 0 || cents > remainingCents()) throw new IllegalArgumentException();
        return new RefundBalance(paidCents, refundedCents + cents);
    }
}
