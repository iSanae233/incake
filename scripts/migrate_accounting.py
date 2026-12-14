""
from pathlib import Path
import argparse,json,os,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


from core.composition.ledger_queries import queries
def main():
    p=argparse.ArgumentParser(description='预览并按审核计划更正历史损益换算，保留全部旧版归档')
    p.add_argument('--root',required=True);p.add_argument('--preview-dir');p.add_argument('--reporting-facts')
    p.add_argument('--apply-plan');p.add_argument('--backup-parent');p.add_argument('--rollback')
    from core.adapters.root_binding import FileRootBinding
    a=p.parse_args();roots=FileRootBinding();root=roots.fresh_root(a.root).path;os.environ['LEDGER_ROOT']=str(root)
    from core import accounting_migration as migration,approved_restatement as ar
    if sum(bool(v) for v in (a.preview_dir,a.apply_plan,a.rollback))!=1:p.error('请选择预览、执行已审核计划或恢复中的一项')
    if a.rollback:
        print(json.dumps(migration.rollback(root,a.rollback,root_binding=roots)));return
    if a.preview_dir:
        plan=migration.prepare(root,a.preview_dir,a.reporting_facts,queries=queries)
        print(json.dumps({'plan':str(Path(a.preview_dir)/'plan.json'),'before':plan['before'],'after':plan['after'],'root_writes':False},ensure_ascii=False));return
    if not a.backup_parent:p.error('执行需要独立备份目录')
    from functools import partial
    from scripts.monthly_runtime import offline_stage
    close = partial(offline_stage, stage="close", roots=roots, missing_prices=ValueError('缺少既有历史汇率，先核对资料，不自动联网'))
    result=migration.apply(root,json.loads(Path(a.apply_plan).read_text(encoding='utf-8')),a.backup_parent,close,root_binding=roots, queries=queries)
    print(json.dumps(result,ensure_ascii=False,default=str))


if __name__=='__main__':main()
