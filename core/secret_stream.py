"""只接受 open(path) 的上游解析器：经匿名管道读取内存解密的凭据。"""

from contextlib import contextmanager
import locale
import os
import threading

from core import secretbox


@contextmanager
def secret_stream(path):
    """明文/DPAPI 文件 → 借用的读端 fd；消费者 open(os.dup(fd), 'r')。

    上游无编码参数，管道按其默认文本编码写入。后台写端支持超过管道容量
    的内容；正常、解析错误、未打开即退出均关闭两端并等待线程结束。
    原读端只由本上下文关闭；open 关闭副本，不会发生 fd 重用后误关其他文件。
    """
    payload = secretbox.read_secret_file(path).encode(locale.getpreferredencoding(False))
    read_fd, write_fd = os.pipe()
    errors = []
    cancelled = threading.Event()

    def write():
        try:
            with os.fdopen(write_fd, "wb") as pipe:
                pipe.write(payload)
        except BrokenPipeError:
            pass  # 消费者提早关闭（如 YAML 解析抛错），保留它自己的异常。
        except OSError:


            if not cancelled.is_set():
                errors.append(True)

    writer = threading.Thread(target=write, name="ledger-secret-stream", daemon=True)
    try:
        writer.start()
    except BaseException:
        os.close(read_fd)
        os.close(write_fd)
        raise
    try:
        yield read_fd
    finally:
        cancelled.set()
        os.close(read_fd)
        writer.join()
    if errors:
        raise OSError("凭据流读取失败")
