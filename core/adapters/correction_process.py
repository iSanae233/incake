""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from core.adapters import json_files

from core.contracts.errors import CorrectionError


def run_candidate(context,preview_id,log):
    env=dict(os.environ,PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1',LEDGER_ROOT=str(context.root),
             LEDGER_CORRECTION_OFFLINE='1',LEDGER_CORRECTION_ORIGIN=str(context.origin))
    command=[sys.executable,'-B','-X','utf8',str(context.code_root/'scripts/correction_worker.py'),
             'candidate',preview_id,context.month+':'+context.stage]
    log = Path(log)
    with TemporaryDirectory(prefix=".candidate-result-", dir=log.parent) as result_dir:
        receipt = Path(result_dir) / "failure.json"
        env['LEDGER_CANDIDATE_FAILURE'] = str(receipt)
        with log.open('ab',buffering=0) as out:
            out.write(f'{context.month} {context.stage}\n'.encode())
            result=subprocess.run(command,cwd=context.code_root,env=env,stdin=subprocess.DEVNULL,
                                  stdout=out,stderr=subprocess.STDOUT,timeout=600)
        if result.returncode:
            try:
                failure = json_files.read_json(receipt, default={})
            except (OSError, ValueError):
                failure = {}
            if (isinstance(failure, dict) and context.stage == 'apply'
                    and failure.get('month') == context.month and isinstance(failure.get('detail'), str)):
                if failure.get('code') == 'acquisition_quote_missing':
                    raise CorrectionError(failure['detail'], code=failure['code'], status=409, month=context.month)
                if failure.get('code') == 'queue_unresolved':
                    raise CorrectionError('本月还有未确认的账单，请核对后重新预览。',
                                          code='queue_unresolved', status=409, month=context.month)
            raise CorrectionError('更正后的账本未通过入账或出表校验，请查看任务详情。',
                                  code='candidate_validation_failed',status=409,month=context.month)
