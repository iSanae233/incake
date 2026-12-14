"""Stage names shared by monthly execution, cancellation and HTTP validation."""
# all  = extract→apply→close 一气呵成（队列有未决项时在 extract 后停下，
#        日志会说清还差什么）——已结账月份收到补传账单时的重新入账入口
# book = apply→close：队列确认完毕后的「入账并出报表」一键（四步法第④步）。
#        未决项 > 0 时直接拒绝，不动账本
CORRECTION_STAGES = ("correction_preview", "correction_execute", "correction_recover")
STAGES = ("extract", "apply", "close", "book", "all", *CORRECTION_STAGES)

# apply 绝不可取消：一旦进入 write_marked_block 写月文件，截断产物会让后续
# apply 全部失效（现已报 BrokenBlockError，但半截账本仍需人工收拾）。
# 且它还会改 main.bean / rules.yaml / durables.yaml，取消要整组回滚才安全。
CANCELLABLE = frozenset({"extract", "close", "correction_preview"})
