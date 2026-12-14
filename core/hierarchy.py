""



























































from dataclasses import dataclass
from typing import Optional

from core.domain.account_vocabulary import (
    ACCUM_DEP_L1, CN_L1_BY_ROOT, CN_L1_ORDER, FVADJ_SUFFIX, ROOT_CN, SIDE_ROOT, is_fvadj,
)
from core.report_model import ACCUM_DEP_LABEL

__all__ = [
    "FVADJ_SUFFIX", "L4_COST", "L4_FAIR_VALUE", "L4_ORIGINAL", "L4_ACCUM_DEP",
    "L4_ORDER", "FIXED_ASSET_L1", "DURABLES_SOURCE", "L1_FOLD", "NO_L1_LABEL",
    "Level", "is_fvadj", "fvadj_base", "fvadj_sibling", "logical_l1",
    "parent_of", "leaf_of", "derive", "tree",
]

# ── 四级（计量属性）的四个成员（正本 §一「计量属性层的三个成员」+ 原值）──
L4_COST = "成本"
L4_FAIR_VALUE = "公允价值变动"
L4_ORIGINAL = "原值"
L4_ACCUM_DEP = ACCUM_DEP_LABEL          # 「减：累计折旧」，与报表标签同源

#: 属性行的列示顺序。备抵/调整行排在本体之后——与
#: `report_model._row_sort_key`（坑 36：AccumDep 按科目名字典序会跑到原值
#: 前面）同一条读序纪律，只是这里的对象是逻辑属性行而不是报表行。
L4_ORDER = (L4_COST, L4_FAIR_VALUE, L4_ORIGINAL, L4_ACCUM_DEP)

FIXED_ASSET_L1 = "固定资产"

#: 三级层的**非账本来源**标记：件来自 `config/durables.yaml`。
DURABLES_SOURCE = "durables"

#: 逻辑一级折叠：备抵汇总科目不独立成节，折回被备抵的那个一级科目。
#: **只有备抵科目**在这里——「货币资金」那种把三个一级科目合并列示的
#: 组名是**资产负债表列报组**（`report_model.BS_CASH_L1`），不是逻辑层级，
#: 混进来就是坑 135 的第二次（顺序表/列报组≠词表）。
L1_FOLD = {ACCUM_DEP_L1: FIXED_ASSET_L1}

#: 固定资产两个物理汇总科目 → 它承载的计量属性。
_L4_BY_L1 = {FIXED_ASSET_L1: L4_ORIGINAL, ACCUM_DEP_L1: L4_ACCUM_DEP}

#: cn_l1 → beancount 科目根（词表本来就是按根分段定义的，这里只是反查）。
ROOT_BY_CN_L1 = {l1: root for root, words in CN_L1_BY_ROOT.items()
                 for l1 in words}

#: beancount 科目根 → 产品语言 side（`exp`/`inc`），仅损益两根有。
SIDE_BY_ROOT = {root: side for side, root in SIDE_ROOT.items()}



NO_L1_LABEL = "（缺一级科目）"

_L4_RANK = {name: i for i, name in enumerate(L4_ORDER)}


# ── 名字层面的判据 ──────────────────────────────────────────────

def fvadj_base(account) -> Optional[str]:
    """`X-FVAdj` → `X`；不是调整科目返回 None。"""
    acc = str(account or "")
    return acc[:-len(FVADJ_SUFFIX)] if is_fvadj(acc) else None


def fvadj_sibling(base) -> str:
    """`X` → `X-FVAdj`（该科目**若有**调整兄弟，名字就是这个）。"""
    return f"{base}{FVADJ_SUFFIX}"


def logical_l1(cn_l1) -> str:
    """一级科目的**逻辑**取值：备抵科目折回被备抵者（见 `L1_FOLD`）。"""
    s = str(cn_l1 or "").strip()
    return L1_FOLD.get(s, s)


def parent_of(account) -> str:
    """父科目名（`A:B:C` → `A:B`）；顶段返回空串。"""
    acc = str(account or "")
    return acc.rsplit(":", 1)[0] if ":" in acc else ""


def leaf_of(account) -> str:
    """末段（`Assets:Invest:ZA:AAPL` → `AAPL`）。"""
    return str(account or "").rsplit(":", 1)[-1]


# ── 推导结果 ────────────────────────────────────────────────────

@dataclass(frozen=True)
class Level:
    """一个科目的三、四级坐标。

    · `cn_l3` / `cn_l4` —— 正本里的三级/四级取值，推不出来就是 None
      （**不编**：`None` 的意思是「这个科目族没有这一层」，不是「还没标」）。
    · `owner` —— 提供**二级（账户/项目）节点身份**的物理科目。标的行的
      owner 是它的父科目（账户），其余科目的 owner 是自己。
    · `structural` —— 空父科目：只提供二级节点，不占逻辑层、不承载余额行。
    · `l3_source` —— 三级层不来自账本时的来源标记（现只有 `"durables"`）。
    """
    cn_l3: Optional[str] = None
    cn_l4: Optional[str] = None
    owner: str = ""
    structural: bool = False
    l3_source: Optional[str] = None

    def as_dict(self):
        """下发形态。`structural` 恒下发（布尔字段省略会让前端去猜）；
        `l3_source` 只在有来源时出现（省略即「三级层来自账本」）。"""
        out = {"cn_l3": self.cn_l3, "cn_l4": self.cn_l4,
               "structural": self.structural}
        if self.l3_source:
            out["l3_source"] = self.l3_source
        return out


def _rows_index(rows):
    """`booking.list_accounts()` 形状的清单 → {科目名: 行}（顺带容错）。"""
    out = {}
    for r in rows or ():
        acc = str((r or {}).get("account") or "").strip()
        if acc:
            out[acc] = r
    return out


def derive(rows, *, unit_cost=None):
    """推导全科目的三、四级坐标 → `{科目名: Level}`。**纯函数。**

    `rows`：`core.booking.list_accounts()` 的形状（只用 `account` 与
        `cn_l1`）。调用方要不要先剔除已删除科目，由调用方决定。
    `unit_cost`：政策标的族 `{基础科目: (报价币, 调整兄弟科目)}`，形状同
        `config.policy.unit_cost()`。不传就只按 `-FVAdj` 后缀认亲——两条
        判据互为交叉校验：政策表说了但账本里没有那个兄弟科目，标的照样
        成立（`cn_l4="成本"`）；账本里有兄弟科目但政策表没登记（新建仓
        还没跑过月末计量），也照样成立。**认亲的两条路都走得通，才不会
        出现「政策改了名单、界面上标的少了一个」这种静默错位。**
    """
    index = _rows_index(rows)
    declared = set(index)

    # ① 标的 ↔ 调整兄弟的配对：政策表优先，科目名后缀兜底
    base_of = {}          # 调整科目 → 基础科目
    bases = set()         # 标的本体科目
    for base, pair in (unit_cost or {}).items():
        if base not in declared:
            continue
        bases.add(base)
        adj = (pair[1] if isinstance(pair, (tuple, list)) and len(pair) > 1
               else fvadj_sibling(base))
        if adj in declared:
            base_of[adj] = base
    for acc in declared:
        base = fvadj_base(acc)
        if base is None or acc in base_of:
            continue
        if base in declared:
            base_of[acc] = base
            bases.add(base)
        # base 未声明的孤儿调整科目：不认亲（见下方 ③ 的兜底）

    # ② 逐科目定坐标
    out = {}
    for acc in sorted(declared):
        cn_l1 = str((index[acc] or {}).get("cn_l1") or "").strip()

        l4_fixed = _L4_BY_L1.get(cn_l1)
        if l4_fixed:
            # 固定资产分支：三级层是台账登记件（一个科目对多件，推不出来）
            out[acc] = Level(cn_l3=None, cn_l4=l4_fixed, owner=acc,
                             l3_source=DURABLES_SOURCE)
            continue

        anchor = base_of.get(acc, acc if acc in bases else None)
        if anchor is None:
            # ③ 其余科目（含孤儿调整科目：认不到本体就只报属性，不乱归位）
            cn_l4 = L4_FAIR_VALUE if is_fvadj(acc) else None
            out[acc] = Level(cn_l3=None, cn_l4=cn_l4, owner=acc)
            continue

        parent = parent_of(anchor)
        if parent in declared:
            cn_l3, owner = leaf_of(anchor), parent
        else:
            # 标的住在商品码里（Kraken 一个科目混记 BTC/ETH/…）：没有
            # 三级层，两条属性行直接挂在账户节点下
            cn_l3, owner = None, anchor
        out[acc] = Level(cn_l3=cn_l3,
                         cn_l4=L4_FAIR_VALUE if acc in base_of else L4_COST,
                         owner=owner)

    # ④ structural：被别人当 owner、自己又没有任何计量属性
    owners = {lv.owner for acc, lv in out.items() if lv.owner != acc}
    for acc in list(out):
        lv = out[acc]
        if acc in owners and lv.cn_l3 is None and lv.cn_l4 is None:
            out[acc] = Level(cn_l3=None, cn_l4=None, owner=acc, structural=True)
    return out


# ── 树的组装 ────────────────────────────────────────────────────

def _root_of(account, cn_l1):
    ""


    return ROOT_BY_CN_L1.get(cn_l1) or str(account or "").split(":")[0]


def _node(kind, label, root, **extra):
    node = {"kind": kind, "label": label, "root": root,
            "root_cn": ROOT_CN.get(root, root)}
    side = SIDE_BY_ROOT.get(root)
    if side:
        node["side"] = side
    node.update(extra)
    node["children"] = extra.get("children") or []
    return node


def _l2_label(row, account):
    """二级节点的标签：资产负债类是账户名、损益类是项目名——两者都住在
    `cn_l2` 里（正本 §二），所以这里不必分家。缺 cn_l2 时退 cn_l1、再退
    科目名，与 `report_model` 行标签同一条退化链。"""
    if not row:
        return account
    return (row.get("cn_l2") or row.get("cn_l1") or account)


def _attr_node(account, row, level, root):
    node = _node("attr", level.cn_l4, root, account=account)
    if row and row.get("closed"):
        node["closed"] = True
    return node


def tree(rows, *, unit_cost=None, levels=None, registry_index=None,
         durables=()):
    """按逻辑四级组装科目树 → `[l1 节点, ...]`（`GET /api/accounts/tree`）。

    `rows`：`booking.list_accounts()` 形状，**调用方负责剔除已删除科目**
        （删除的语义是「从列表里永远消失」，不是让每个消费方各自过滤一遍）。
    `registry_index`：`{科目名: 注册表条目}`（`accounts_registry.index_by_account`
        的产出），给二级节点贴 `account_id` / `display_name`。
    `durables`：固定资产台账条目（`core.durables.load()` 形状，只用
        `id`/`name`），**顺序即登记顺序**，也是树里件的顺序。

    **只给结构，不给数字**：任何金额、币种分行都不在这里（见模块文档串
    「币种不进这里」）。
    """
    index = _rows_index(rows)
    levels = levels if levels is not None else derive(rows, unit_cost=unit_cost)
    reg = registry_index or {}

    # l1 → owner → (cn_l3 或 None) → [属性行/叶子]
    groups: dict = {}
    fixed_attrs = []
    for acc in sorted(index):
        lv = levels.get(acc) or Level(owner=acc)
        row = index[acc]
        cn_l1 = logical_l1(row.get("cn_l1"))
        if lv.l3_source == DURABLES_SOURCE:
            fixed_attrs.append((acc, row, lv))
            continue
        if lv.structural:
            # 空父科目**不占逻辑层**：不自己进树，只在名下标的行把它认作
            # owner 时，作为那个二级节点出现（`_l2_node` 会去 index 里取它
            # 的 cn_l2 与注册表身份）。所以这里不预建桶——预建会在「空父与
            # 名下标的的 cn_l1 不同」时留下一个空的二级节点。
            continue
        bucket = groups.setdefault(cn_l1, {}).setdefault(lv.owner, {})
        bucket.setdefault(lv.cn_l3, []).append((acc, row, lv))

    out = []
    seen_l1 = []
    for cn_l1 in list(CN_L1_ORDER) + sorted(groups):
        cn_l1 = logical_l1(cn_l1)
        if cn_l1 in seen_l1:
            continue
        if cn_l1 == FIXED_ASSET_L1:
            seen_l1.append(cn_l1)
            node = _fixed_asset_l1(fixed_attrs, durables)
            if node:
                out.append(node)
            continue
        owners = groups.get(cn_l1)
        if not owners:
            continue
        seen_l1.append(cn_l1)
        root = _root_of(sorted(owners)[0], cn_l1)
        children = [_l2_node(owner, buckets, index, levels, reg)
                    for owner, buckets in sorted(owners.items())]
        out.append(_node("l1", cn_l1 or NO_L1_LABEL, root, children=children))
    return out


def _l2_node(owner, buckets, index, levels, reg):
    """一个二级（账户/项目）节点及其下的三级/属性层。"""
    row = index.get(owner)
    lv = levels.get(owner) or Level(owner=owner)
    root = _root_of(owner, str((row or {}).get("cn_l1") or "").strip())
    children = []
    # 三级层（标的）：按标的代码排；同一标的下的属性行按 L4_ORDER 排
    for cn_l3 in sorted(k for k in buckets if k is not None):
        attrs = sorted(buckets[cn_l3],
                       key=lambda t: (_L4_RANK.get(t[2].cn_l4, 99), t[0]))
        children.append(_node(
            "l3", cn_l3, root,
            children=[_attr_node(a, r, l, root) for a, r, l in attrs]))
    # 直接挂在二级下的行：有计量属性的成属性行；两级皆无的就是二级节点本身
    direct = sorted(buckets.get(None) or [],
                    key=lambda t: (_L4_RANK.get(t[2].cn_l4, 99), t[0]))
    for acc, r, l in direct:
        if l.cn_l4 is None:
            continue          # 就是 owner 自己（叶子），下面挂 account
        children.append(_attr_node(acc, r, l, root))

    node = _node("l2", _l2_label(row, owner), root, children=children)
    # `account` 只在这个节点**没有自己的属性行**时出现：Kraken 那种账户的
    # 余额落在「成本」属性行上，二级节点再挂一个同名 account 会让前端把
    # 同一笔余额读两遍。空父科目（structural）没有余额层，但物理名要给
    # 专业面寻址用，所以照样下发。
    if lv.cn_l4 is None:
        node["account"] = owner
    if lv.structural:
        node["structural"] = True
    if row and row.get("closed"):
        node["closed"] = True
    hit = reg.get(owner)
    if hit:
        node["account_id"] = hit["id"]
        node["display_name"] = hit["name"]
    return node


def _fixed_asset_l1(fixed_attrs, durables):
    """固定资产分支：**本类没有二级（账户/项目）层**——一级下面直接是台账
    登记件（正本 §二：二级=台账登记的每一件资产，数据源=固定资产台账），
    件下面挂「原值 / 减：累计折旧」两条属性行。件层的 `kind` 仍是 `l3`
    （它是正本 §一的「三级=标的/子明细」那一格，不是账户），所以固定资产
    分支的逻辑深度比投资分支少一层——正本 §一明说「允许不同类不同深」。

    台账为空（还没登记过大件）时两条属性行直接挂在一级下：件层是台账给的，
    没有台账就没有件，**不编一个假的件名**。
    """
    if not fixed_attrs:
        return None
    root = _root_of(fixed_attrs[0][0], FIXED_ASSET_L1)
    attrs = sorted(fixed_attrs, key=lambda t: (_L4_RANK.get(t[2].cn_l4, 99),
                                               t[0]))
    if not durables:
        return _node("l1", FIXED_ASSET_L1, root,
                     children=[_attr_node(a, r, l, root) for a, r, l in attrs])
    items = []
    for it in durables:
        items.append(_node(
            "l3", str((it or {}).get("name") or ""), root,
            item_id=(it or {}).get("id"), source=DURABLES_SOURCE,
            children=[_attr_node(a, r, l, root) for a, r, l in attrs]))
    return _node("l1", FIXED_ASSET_L1, root, children=items)
