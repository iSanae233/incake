"""Preview-pinned settlement/tax correction; no extraction or v1→v2 migration."""
from pathlib import Path
import argparse
import json
import os
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def main():
    p=argparse.ArgumentParser(description='按明确代付及股息税依据预览/执行既有账务更正')
    p.add_argument('--root',required=True);p.add_argument('--approval');p.add_argument('--preview-dir')
    p.add_argument('--apply-plan');p.add_argument('--backup-parent');p.add_argument('--rollback')
    from core.adapters.root_binding import FileRootBinding
    a=p.parse_args();roots=FileRootBinding();root=roots.fresh_root(a.root).path;os.environ['LEDGER_ROOT']=str(root)
    from core.composition.ledger_queries import queries
    from core import financial_correction as service,accounting_migration as guard
    if sum(bool(v) for v in (a.preview_dir,a.apply_plan,a.rollback))!=1:p.error('请选择预览、执行计划或恢复中的一项')
    if a.rollback:
        print(json.dumps(guard.rollback(root,a.rollback,root_binding=roots),ensure_ascii=False));return
    if a.preview_dir:
        if not a.approval:p.error('预览需要审批事实文件')
        import yaml
        approval=yaml.safe_load(Path(a.approval).read_text(encoding='utf-8'))
        plan=service.prepare(root,a.preview_dir,approval, queries=queries)
        print(json.dumps(dict(plan=str(Path(a.preview_dir)/'plan.json'),records=plan['records'],root_writes=False),ensure_ascii=False));return
    if not a.backup_parent:p.error('执行需要账本外备份目录')
    from scripts import monthly_runtime as monthly
    from core.composition.ledger_queries import queries
    from functools import partial
    from core.composition.booking_files import write_account_block
    def book(where,month):
        from core.application import extraction_versions as extract_versions
        if extract_versions.check(where,month,for_write=True)['flag']:
            from core.adapters.beancount_read import read_ledger
            service.replay_booked(where,month,read_ledger=read_ledger,read_approved=queries.correction_facts.approved_document)
        else:
            monthly.offline_stage(where, month, stage="apply", roots=roots)
    close = partial(monthly.offline_stage, stage="close", roots=roots)
    plan=json.loads(Path(a.apply_plan).read_text(encoding='utf-8'))
    print(json.dumps(service.apply(root,plan,a.backup_parent,book,close,load_ledger=queries.load,root_binding=roots, queries=queries, write_block=write_account_block),ensure_ascii=False,default=str))


if __name__=='__main__':main()
