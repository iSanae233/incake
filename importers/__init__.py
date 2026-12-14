""


































from core.contracts.source_formats import BALANCE_API_SNAPSHOT, BALANCE_BASIS_META, BALANCE_DERIVED

# ── 清洗过的商户名：账单原文的对方栏（metadata 键 `payee_raw`）──────────
#
# 解析器把结单上那串难读的商户串清洗成可读的 payee 时（首例：汇丰卡消费，
# 见 importers/hsbc_pdf.py「商户串清洗」一节），**账单原文的对方栏**落在
# 这个键里——没有独立商户列的结单，原文就是空串。
#
# 为什么非落不可：条目 id（`core/queue.txn_id`）的指纹算 payee。清洗只是
# 展示，不许改变一笔账的身份；指纹见到这个键就按它算「对方」一栏，id 与
# 清洗前逐字节相同，已归档月的队列决定与改判照常对得上。
#
# 消费端 `core/queue.PAYEE_RAW_META` 是同一个字面量（core 不 import
# importers，两处同值由 tests/test_hsbc_merchant_clean.py 钉住）。
PAYEE_RAW_META = "payee_raw"
