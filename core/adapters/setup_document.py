"""Physical setup document, including the existing legacy migration input."""
import yaml

from core.contracts.account_record_paths import setup_path


def load(root):
    from core import read_context
    p = setup_path(root)
    if read_context.path_kind(p) == "missing":
        return {"version": 1, "assets": []}
    return read_context.yaml_document(p) or {"version": 1, "assets": []}


def _leading_comment(p):
    """文件顶端连续的 `#` 行（原样含换行），供 `save()` 整体重写时保留。

    只认**紧贴文件开头**的注释块——第一行不是 `#` 就是空字符串。不用
    ruamel 之类的 round-trip YAML 库（会引入新依赖），手工拼接即可：
    `yaml.safe_dump` 不认识注释，只能在它输出的正文前面把原有的头部
    原样接回去。
    """
    if not p.exists():
        return ""
    out = []
    for line in p.read_text(encoding="utf-8").splitlines(keepends=True):
        if not line.startswith("#"):
            break
        out.append(line)
    return "".join(out)


def write(root, doc):
    p = setup_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    header = _leading_comment(p)
    body = yaml.safe_dump(doc, allow_unicode=True, sort_keys=False)
    p.write_text(header + body, encoding="utf-8")
