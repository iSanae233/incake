"""Provider failure values shared by source facts and online adapters."""


class SourceAccountError(ValueError):
    """Safe account-scope failure. Messages never include a provider identifier."""

    def __init__(self, reason_code):
        self.reason_code = reason_code
        super().__init__({
            "ibkr_account_scope": "请将 IBKR Flex Query 限定为一个账户，并确认报表包含一致的账户编号。",
            "ibkr_account_changed": "IBKR 报表与已验证账户不一致，请恢复原账户的 Flex Query 并重新验证。",
            "ibkr_account_unbound": "请先在连接设置中重新验证 IBKR 凭据，确认这本账使用的账户。",
            "za_invest_account_scope": "众安投资目前每本账仅支持一个投资账户，请核对账户设置和后四位。",
            "za_invest_account_mismatch": "众安投资结单的账户编号缺失、不一致或与登记尾号不符，请核对后重新上传。",
        }[reason_code])


class SourceError(RuntimeError):
    def __init__(self, channel, phase, reason='incomplete', status=None):
        self.channel, self.phase, self.reason, self.status = channel, phase, reason, status
        details = {
            'incomplete': '必需来源资料不完整，请核对该渠道原始资料后重新识别',
            'profile_ambiguous': '返回多份账户资料，无法确定本账本对应的资料，请核对授权范围',
            'protocol': '返回资料不完整或格式异常，请稍后重新识别',
            'authorization': '访问授权或权限未通过，请核对在线取数设置后重新识别',
            'certificate': '安全证书验证未通过，请核对本机时间和证书信任后重新识别',
            'tls': '安全连接未能建立，请检查网络连接后重新识别',
            'eof': '安全连接提前结束，自动重试后仍未恢复，请稍后重新识别',
            'connection': '连接暂时中断，自动重试后仍未恢复，请稍后重新识别',
            'timeout': '连接或读取超时，自动重试后仍未恢复，请稍后重新识别',
            'deadline': '在线获取已达到等待时限，请稍后重新识别',
            'http': '服务暂时无法完成请求，请稍后重新识别',
        }
        suffix = f'（HTTP {status}）' if status is not None else ''
        super().__init__(f'{channel} {phase}：{details[reason]}{suffix}；本次识别未完成，原识别结果和人工确认保留。')
