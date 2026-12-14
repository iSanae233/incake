"""全局事实序号 `record_seq`：`<数据根>/facts.seq`。

架构 v2 §6 把事实层定义成「只追加、永不改删」，每条事实带一个**全局单调
递增**的录入序号 `record_seq`。这一版还没有事实库，但序号本身可以先立
起来——它是后面所有「这条事实是什么时候进来的、比那条早还是晚」的问句
唯一能回答的东西，且一旦有条目发出去就再也改不了口径，所以越早立越好。

**为什么是一个文件里的一个整数，而不是时间戳**：时间戳既不单调（系统时钟
可回拨、夏令时、跨机器同步）也不唯一（同一秒内两次上传）。序号只需要
「后发放的一定更大」，一个计数器就够，且人眼可读、可 diff、可在事故时手改。

**为什么不用 mtime**（坑 45 的延伸）：`facts.seq` 的真值是**内容**，不是
文件时间戳。两条纪律：
  ① 任何按 mtime 判失效的缓存签名都不许把 facts.seq 算进去——它每次发放
     都变，会把整份缓存无谓打穿；
  ② 反过来也别想拿 mtime 当「最后一次发放时间」用——原子写走的是
     `.part → os.replace`，mtime 是替换时刻，不是发放时刻。要时间就把它
     和序号一起写进使用方自己的记录里（`.uploads.yaml` 的 `uploaded_at`、
     extract 留档头的 `archived_at` 都是这么做的）。

**发放点**（本纪元起，共两处）：
  - `core/uploads.py`：`.uploads.yaml` 每条 entry 一个 `seq`（被覆盖的旧
    内容推进 history 时把它自己的 `seq` 一起带走）；
  - `scripts/close_month.py`：每次 stage_extract 的产物留档一个 `seq`。

**容缺**：纪元之前落盘的条目没有 `seq`——读取端一律 `.get("seq")`，缺就是
缺，不回填、不重编号。回填等于伪造「它当时就有序号」，那是事实层最不该
干的事。
"""

import os
import time
from pathlib import Path

SEQ_NAME = "facts.seq"




LOCK_TIMEOUT = 5.0


def seq_path(root):
    return Path(root) / SEQ_NAME


def _read(p):
    """当前计数。文件不存在/为空/被手改成非整数一律读作 0——序号发放不该
    因为一份辅助文件坏掉就把上传或结账炸掉，坏了就从头再来（单调性由
    「只增不减」保证，重号的代价远小于流程中断）。"""
    try:
        text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return 0
    try:
        n = int(text.strip() or 0)
    except ValueError:
        return 0
    return n if n > 0 else 0


def peek(root):
    """已发放到的最大序号；从未发放过为 0。**不发放**。"""
    return _read(seq_path(root))


def _acquire(lock):
    """`O_CREAT|O_EXCL` 独占建文件——Windows 上没有 fcntl，这是唯一跨平台
    可靠的原子「谁先建出来谁持锁」。"""
    deadline = time.monotonic() + LOCK_TIMEOUT
    while True:
        try:
            os.close(os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return True
        except FileExistsError:
            if time.monotonic() >= deadline:
                # 陈旧锁：夺回来，再抢不到就裸跑（见 LOCK_TIMEOUT 的说明）
                try:
                    lock.unlink()
                except OSError:
                    pass
                try:
                    os.close(os.open(str(lock),
                                     os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                    return True
                except OSError:
                    return False
            time.sleep(0.01)
        except OSError:
            return False


def next_seq(root):
    """发放下一个序号（从 1 起），原子读-增-写，返回新序号。

    读增写整段在锁内；落盘走 `.part → os.replace`，半截数字不会被下一次
    读取当真。调用方拿到号之后自己负责把它记进事实里——号发出去就算用掉，
    记录失败留一个洞，不回收。
    """
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    p = seq_path(root)
    lock = p.with_name(p.name + ".lock")
    held = _acquire(lock)
    try:
        n = _read(p) + 1
        tmp = p.with_name(p.name + ".part")
        tmp.write_text(f"{n}\n", encoding="utf-8", newline="\n")
        os.replace(tmp, p)
        return n
    finally:
        if held:
            try:
                lock.unlink()
            except OSError:
                pass
