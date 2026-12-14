"""自动生成块的幂等写入原语。

从 scripts/close_month.py:write_month_block() 抽出——该语义已在实战中
验证过（tests/test_close_month.py::test_refuses_manual_month_file），
现供三处复用：

  ledger/<年>/<月>.bean   auto-import 块（并账）
  opening.bean            期初 pad + balance 机械部分（建账页生成）
  accounts.bean           open 指令（建账页生成）

核心约定：**文件已存在、非空、且没有标记行时拒绝写入**。手工维护的
文件里插入自动块会造成重复入账，宁可报错也不能猜。
"""

import re
import sys
from pathlib import Path
from core.adapters.read_storage import FileReadStorage, file_ref
from core.adapters.storage_atomic import replace_bytes
from core.application.ports.apply_writer import ApplyWriter
from core.contracts.errors import ManualFileError
from core.contracts.month_files import included_month

_storage=FileReadStorage()


def _exists(path):
    return _storage.probe(file_ref(path)).revision.kind!='missing'


def _read_text(path):
    try:return _storage.read_blob(file_ref(path)).data.decode('utf-8').replace('\r\n','\n').replace('\r','\n')
    except OSError as exc:
        if exc.filename is not None:exc.filename=str(Path(path))
        raise


def _replace(path,text,writer):
    data=text.encode('utf-8')
    if writer is not None:
        writer.replace(Path(path),data)
    elif sys.platform=='darwin':
        replace_bytes(path,data,sharing_attempts=1,mode_policy='preserve-posix',sync_directory=True)
    else:
        # Unmigrated platform: retain the old external file-adapter behavior.
        Path(path).parent.mkdir(parents=True,exist_ok=True)
        Path(path).write_text(text,encoding='utf-8',newline='\n')

# ── 月账本自动块的标记行（**唯一定义处**）───────────────────────────
#
# `scripts/close_month.py` 与 `core/entries.py` 都要认这两行：前者写自动块，
# 后者在月文件不存在时把空自动块**先播下去**（否则手动分录会让月文件变成
# 「非空且无标记」，下一次并账当场被 ManualFileError 拒绝——坑 14 的语义
# 落在了不该落的地方）。两处各写一份字面量就是两份口径，改了说明文字必
# 分岔，故收在这里。
#
# `write_marked_block` 的匹配键取「（」之前的部分，所以括号里的说明文字
# 可以改版而不破坏幂等性——`core/demo.py` 的演示块用的就是另一段说明。
from core.contracts.month_files import AUTO_MARK_IN, AUTO_MARK_OUT


from core.contracts.operation_paths import month_file


class BrokenBlockError(Exception):
    """开标记在、闭标记缺——块被截断，拒绝写入。

    此前这里是**静默无操作**：正则匹配不到闭标记，sub 原样返回，函数却
    报告 'replaced'。调用方以为并账写进去了，实际账本一条分录都没有。
    半截产物（写盘中途断电/取消）或手工误删一行都会造成这种状态。
    """

    def __init__(self, path, mark_out):
        self.path, self.mark_out = path, mark_out
        super().__init__(
            f"{path} 里有自动块的开始标记但找不到结束标记，块已损坏。"
            f"请检查文件并补回该行，或整块删除后重跑：\n{mark_out}"
        )




def write_marked_block(path, mark_in, mark_out, body_lines,
                       header=None, mark_key=None, what="自动写入", *, writer: ApplyWriter | None = None):
    """在 path 内幂等维护 [mark_in, ...body..., mark_out] 块。

    mark_key  用于匹配既有块的稳定前缀，默认取 mark_in 在「（」之前的部分——
              这样标记行括号里的说明文字可以改版而不破坏幂等性。
    header    文件不存在时写在块前的首行注释。
    what      拒绝写入时错误文案里的动作名（并账 / 生成科目表 …）。

    返回 'created' | 'replaced' | 'filled'（空文件填入）。
    标记缺失且文件非空时抛 ManualFileError。
    """
    key = mark_key if mark_key is not None else mark_in.split("（")[0]
    block = [mark_in, ""] + list(body_lines) + [mark_out]

    if not _exists(path):
        prefix = f"{header}\n\n" if header else ""
        _replace(path,prefix + "\n".join(block) + "\n",writer)
        return "created"

    text = orig = _read_text(path)
    if key in text:
        pat = re.compile(re.escape(key) + r".*?" + re.escape(mark_out), re.S)
        text, n = pat.subn(lambda _match: "\n".join(block), text)
        if n == 0:
            # 开标记在但闭标记不在 → 宁可报错也不能假装写成功
            raise BrokenBlockError(path, mark_out)
        status = "replaced"
    elif text.strip():
        raise ManualFileError(path, mark_in, mark_out, what)
    else:
        text = "\n".join(block) + "\n"
        status = "filled"

    # 内容逐字节没变就不落盘（F-78：只有改动才让下游过期——原样重跑一次
    # 并账不该顶起月文件的 mtime，让出表那一步以为账本变了）
    if text != orig:
        _replace(path,text,writer)
    return status


def write_appended_block(path, mark_in, mark_out, body_lines,
                         header=None, mark_key=None, *, writer: ApplyWriter | None = None):
    ""












    current = _read_text(path) if _exists(path) else None
    text, status = render_appended_block(path,current,mark_in,mark_out,body_lines,header,mark_key)
    _replace(path,text,writer)
    return status


def render_appended_block(path,text,mark_in,mark_out,body_lines,header=None,mark_key=None):
    key = mark_key if mark_key is not None else mark_in.split("（")[0]
    block = "\n".join([mark_in, ""] + list(body_lines) + [mark_out])
    if text is None:
        prefix = f"{header}\n\n" if header else ""
        return prefix + block + "\n", "created"
    if key in text:
        pattern = re.compile(re.escape(key) + r".*?" + re.escape(mark_out), re.S)
        updated, count = pattern.subn(lambda _match: block, text)
        if count == 0:
            raise BrokenBlockError(path, mark_out)
        return updated, "replaced"
    if text.strip():
        return text.rstrip("\n") + "\n\n" + block + "\n", "appended"
    return block + "\n", "appended"


def ensure_month_include(root, month, *, writer: ApplyWriter | None = None):
    """main.bean 里保证有该月的 include（**唯一实现**）。

    并账（`close_month.write_month_block`）与手动记一笔（`core/entries.py`）
    都要它：月文件建出来却没进 include 链，账里就是没有这笔——数字不错、
    只是少，属于本仓库最难发现的那类谎。

    插在最后一条 `include "ledger/<年>/"` 之后（保持月份聚在一起）；一条
    都没有的新账本追加到文件末尾。返回是否真的写了。
    """
    root = Path(root)
    main_bean = root / "main.bean"
    if not _exists(main_bean):
        return False
    updated = render_month_include(_read_text(main_bean),month)
    if updated is None:
        return False
    _replace(main_bean,updated,writer)
    return True


def render_month_include(text, month):
    inc = f'include "ledger/{month[:4]}/{month[5:7]}.bean"'
    lines = text.splitlines()
    idx = len(lines) - 1
    for i, line in enumerate(lines):
        linked = included_month(line)
        if linked == month:
            return None
        if linked:
            idx = i
    lines.insert(idx + 1, inc)
    return "\n".join(lines) + "\n"


def has_marked_block(path, mark_key):
    """文件是否已含指定标记块（月度状态机判断「已并账」用）。"""
    if not _exists(path):
        return False
    return mark_key in _read_text(path)
