# 订单服务

消费 RefundSucceeded 时在事务内锁定订单，按 refundId 查重。已入账的回调直接返回原结果。新退款先用 RefundBalance.credit 检查余额，再插入成功明细并更新订单累计金额，任何一步失败都回滚。

GET /orders/{orderId} 返回 refundStatus 和 remainingCents。第一次到账后为 PARTIAL、7000，第二次为 FULL、0。
