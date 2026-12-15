import java.time.Instant;

record RefundSucceeded(String orderId, String refundId, long cents, Instant succeededAt) {}
