"""Shared exception values. No I/O, lifecycle, framework or implicit root."""


class CloseError(Exception):
    """结账失败（P2b：取代此前散在各 stage 的十处 `sys.exit`）。

    为什么不再直接 `sys.exit`：`sys.exit` 抛的是 `SystemExit`，进程内调用者
    （将来的「重述差异」要在一个进程里把同一个月按两套规则各推一遍）除非
    显式接 `BaseException` 否则接不住，接住了也分不清「结账失败」与「有人
    真的想退出」。异常化之后，编排逻辑对**库**与对 **CLI** 是同一份。

    **CLI 行为逐字节不变**由 `main()` 兜底：`except CloseError` 之后原样
    `sys.exit(...)`——带 `code` 的按原退出码退（子进程失败沿用被调方的
    退出码），不带的把文案交给 `sys.exit`（写 stderr，退出码 1）。

    `debug`（F-72 ②）：文件路径、命令行这类**给维护者看**的细节不进文案，
    挂在这里，由 `main()` 在退出前按日志调试级（`[debug] ` 前缀）打出来。
    """

    def __init__(self, message="", code=None, debug=None):
        super().__init__(message)
        self.code = code
        self.debug = debug

    def exit_arg(self):
        """交给 `sys.exit()` 的实参。"""
        return str(self) if self.code is None else self.code


class SourceRecoveryStartupError(Exception):
    """CLI's existing startup-only recovery error translation boundary."""


class CorrectionError(ValueError):
    def __init__(self, detail, field=None, code='invalid_correction', status=400, **extra):
        super().__init__(detail)
        self.detail, self.field, self.code, self.status = detail, field, code, status
        self.extra = extra


class InitializationError(ValueError):
    def __init__(self,detail,field=None,code='invalid',status=400,**extra):
        super().__init__(detail);self.detail=detail;self.field=field;self.code=code;self.status=status;self.extra=extra


class PeriodError(ValueError):
    def __init__(self,detail,*,code='period_not_ended',status=409):
        super().__init__(detail);self.detail=detail;self.code=code;self.status=status;self.field='month'


class WalletError(Exception):
    def __init__(self, detail, field=None, status=400, options=None):
        super().__init__(detail)
        self.field, self.status, self.options = field, status, options


class SecretboxError(Exception):
    pass


class ViewError(ValueError):
    def __init__(self, detail, field=None, status=400,code=None):
        super().__init__(detail)
        self.field, self.status,self.code = field, status,code


class RefundLinkError(ValueError):
    def __init__(self, detail, field="refund.original", code="invalid_refund_link"):
        super().__init__(detail)
        self.detail, self.field, self.code = detail, field, code


class ApplyRecoveryError(RuntimeError):
    pass


class ApplyCapabilityError(ApplyRecoveryError):
    """This host/filesystem has no supported durable writer."""


class RollbackError(RuntimeError):
    """Keep the pending marker when restoring an interrupted write fails."""


class ManualFileError(Exception):
    """目标文件系手工维护（非空且无标记块）——拒绝写入。"""

    def __init__(self, path, mark_in, mark_out, what="自动写入"):
        self.path, self.mark_in, self.mark_out = path, mark_in, mark_out
        super().__init__(
            f"{path} 已存在且无自动块标记（手工维护）。"
            f"如需{what}，请先在文件中手动加入标记行：\n{mark_in}\n{mark_out}"
        )


class DeleteError(Exception):
    """删除请求本身不合法、余额没清干净，或确认令牌对不上。"""

    def __init__(self, msg, field=None):
        super().__init__(msg)
        self.field = field


class Busy(Exception):
    """已有任务在跑。"""

    def __init__(self, holder):
        self.holder = holder
        super().__init__(
            f"已有任务在运行：{holder.get('run_id') or holder.get('owner')}"
            f"（{holder.get('month','')} {holder.get('stage','')}）。"
            "一个账本同时只能有一个结账在跑。"
        )


class RestatementError(ValueError):
    """Approval, backup or checkpoint is invalid for the requested replay."""


class NotCancellable(Exception):
    """The requested job has passed its cancellable stage."""


class IncompleteReporting(ValueError):
    status = 422

    def __init__(self, issues, *, month=None, archive=None, as_of=None):
        self.issues = issues
        self.month, self.archive, self.as_of = month, archive, as_of
        self.code = 'incomplete_reporting_currency'
        self.currencies = sorted({c for i in issues for c in i.get('currencies', [])})
        self.accounts = sorted({a for i in issues for a in i.get('accounts', [])})
        super().__init__('列报币种或折算依据不完整，请先核对币种范围与行情，原始流水仍可查看')

    def payload(self):
        out = dict(error='Unprocessable Entity', detail=str(self), code=self.code,
                   currencies=self.currencies, accounts=self.accounts)
        if self.month is not None:
            out.update(month=self.month, archive=self.archive, as_of=self.as_of, issues=self.issues)
        return out


class WorkspaceError(Exception):
    """输入不合法或注册表状态不允许该操作。field 供前端定位控件。"""

    def __init__(self, msg, field=None):
        super().__init__(msg)
        self.field = field
