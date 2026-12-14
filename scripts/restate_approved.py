"""Professional explicit approval replay; no extraction or online acquisition."""
from pathlib import Path
import argparse
import json
import os
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


from core.composition.ledger_queries import queries
def main():
    ap=argparse.ArgumentParser(description='按已审核的文件基线、用途和来源依据更正既有账本并重出报表')
    ap.add_argument('--root',required=True)
    ap.add_argument('--plan')
    ap.add_argument('--rewards')
    ap.add_argument('--backup-parent')
    ap.add_argument('--execute',action='store_true')
    ap.add_argument('--rollback',help='外部 execution.json 的精确路径')
    from core.adapters.root_binding import FileRootBinding
    args=ap.parse_args();roots=FileRootBinding();root=roots.fresh_root(args.root).path
    os.environ['LEDGER_ROOT']=str(root)
    from core import approved_restatement as ar
    if args.rollback:
        ar.rollback(root, args.rollback, root_binding=roots)
        print(json.dumps({'restored':True,'root':str(root)},ensure_ascii=False));return
    if not args.plan or not args.rewards or not args.backup_parent:ap.error('需要 --plan、--rewards、--backup-parent')
    import yaml
    plan=json.loads(Path(args.plan).read_text(encoding='utf-8'))
    rewards=yaml.safe_load(Path(args.rewards).read_text(encoding='utf-8'))
    if not args.execute:
        ar.verify_inputs(root,plan,rewards)
        print(json.dumps({'ready':True,'selected':len(plan['selected']),'rewards':len(rewards['records']),
                          'months':plan['months'],'writes':False},ensure_ascii=False));return
    from functools import partial
    from scripts.monthly_runtime import offline_stage
    from core.composition.booking_files import write_account_block
    close = partial(offline_stage, stage="close", roots=roots, missing_prices=ar.RestatementError('缺少既有月末汇率，不自动联网补价'))
    print(json.dumps(ar.execute(root,plan,rewards,args.backup_parent,close,root_binding=roots, queries=queries, write_block=write_account_block),ensure_ascii=False,default=str))


if __name__=='__main__':main()
