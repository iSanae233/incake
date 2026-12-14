"""Account removal facts, shared guards and durable deletion progress."""
import yaml

from core import account_sources
from core.adapters.account_declaration_file import list_accounts
from core.adapters.account_deletion_file import deleted_accounts, load_deleted
from core.adapters.account_deletion_journal import (
    JOURNAL_FILE, clear_journal, journal_path, load_journal, save_journal,
)
from core.contracts.account_record_paths import DELETED_FILE, deleted_path
from core.domain.account_retirement import (
    DeleteError, count_accounts, covered_accounts, journal_view, require_another_account, require_not_deleted,
)


# ── 「已删除」登记 ──────────────────────────────────────────────
#
# 为什么要一份登记文件、而不是从账本文件派生：**「删除」不是任何文件能
# 派生出来的事实**。账本上留下的只有一条 `close`，而 close 同时也是
# 「暂时停用」的落点——两者在 beancount 层面长得一模一样，区别纯粹是
# 用户当时按的是哪个按钮。这是一次性的人类决定，不记下来就丢了。
#
# 住 `config/`：与 `policy-changes.yaml` / `rules.yaml` / `durables.yaml`
# 同一档（随数据根走的账本级登记）。波次 3 的账户注册表接手这个状态时，
# 这里就是它的数据来源。

def save_deleted(root, rows):
    p = deleted_path(root)
    if not rows:
        if p.is_file():
            p.unlink()
        return []
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        yaml.safe_dump({"version": 1, "deleted": list(rows)},
                       allow_unicode=True, sort_keys=False, width=100),
        encoding="utf-8", newline="\n")
    return list(rows)


def guard_not_deleted(root, account, gone=None):
    """已删除的账户不接受任何写入。**删除不可撤销**，这是它与停用的分界。

    停用可以重新启用（再点一次「启用」），删除不行——用户在二次确认时
    看到的就是「永远消失、想再用请新建」，事后再让它复活等于那句话是假的。

    `gone` 是**已经读过一遍**的已删除集合（`deleted_accounts()` 的结果）。
    切片二的能力字段要对注册表里每个账户的每个科目问一遍这条守卫（能力与
    守卫共用同一份判定，不许写第二套规则），逐次重读登记文件就是几十次
    无谓的磁盘往返；判定本身一个字不变。
    """
    require_not_deleted(account, deleted_accounts(root) if gone is None else gone)


def _account_count(root):
    """账本目前一共有几个**账户**：渠道实例 + 手工科目各算一个。

    数的是账户，不是科目——一个实例名下摊开两个科目不算两个账户（同日
    第三轮裁定：删除的单位是账户，不是科目）。已删除的不算数：它已经不
    是「账本里的账户」了。

    每次 `plan()` 恰好针对**一个**账户（账户级删一个实例，手工科目删它
    自己），所以「删完是否还剩别的账户」等价于「现在总数是不是已经只
    剩 1」——不需要单独算「删掉这个之后」的差值。

    **勾选清单只读一遍**：从前这里对每个科目调一次 `_instance()`（每次
    重读 `setup.yaml`），60 个科目就是 60 趟磁盘。切片二把这条守卫挂上了
    读端点（能力字段），那 60 趟会直接压在每一次 `GET /api/booking` 上。
    判定一个字没变——「反查不到实例」与「不在任何实例展开出来的科目里」
    是同一件事，展开仍旧只问 `setup.asset_accounts` 那一份实现。
    """
    gone = deleted_accounts(root)
    assets = account_sources.valid_assets(root)
    instances = {account_sources.instance_key(a) for a in assets}
    owned = {x for a in assets for x in account_sources.asset_accounts(a)}
    return count_accounts(instances, owned, list_accounts(root), gone)


def guard_not_last_account(root):
    ""






    require_another_account(_account_count(root))


def _covers(j, account):
    """Check coverage of this account in the recorded deletion plan."""
    return account in covered_accounts(j)


def resume_target(root, accounts):
    """这批科目里哪一个正被未完成日志管着（**续删入口**），没有就 None。

    按 id 发起的账户级删除要用它：半途失败之后，注册表那条记录看上去
    「有科目已被删除」，能力字段会一律拒绝（这是对的——它已经不是一个
    正常账户了）；但**续删必须还走得通**，所以入口在这儿绕过能力判定，
    直接落到日志管着的那个科目上，`plan()` 随即原样重放当初那份说明。
    """
    j = load_journal(root)
    if j is None:
        return None
    covered = covered_accounts(j)
    return next((a for a in accounts if a in covered), None)
