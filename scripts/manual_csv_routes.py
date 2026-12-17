"""Account-scoped manual CSV. Kept separate from statement upload and source binding."""
import json

from flask import Response, jsonify, request

from core.adapters.manual_csv_receipts import Receipts as _Receipts
from core.application import manual_csv_batch as batch
from core.contracts.errors import CorrectionError
from core.domain.manual_entries import EntryError


def _adapter():
    try:
        from core.adapters.csv_service import Manual as manual_csv
    except ImportError:
        raise CorrectionError("当前版本未安装手工 CSV 读取器。", code="manual_csv_unavailable", status=503) from None
    return manual_csv


def register(bp, root, workspace_routes, entry_write_guard):
    @bp.get('/entries/manual-csv/options')
    def manual_csv_options():
        return jsonify(accounts=batch.options(root(), request.args.get('month'), workspace_routes().queries))

    @bp.get('/entries/manual-csv/template')
    def manual_csv_template():
        lang = request.args.get('lang', 'zh')
        if lang not in ('zh', 'en'):
            raise CorrectionError('请选择模板语言。', 'lang')
        return Response(_adapter().template(lang), mimetype='text/csv',
                        headers={'Content-Disposition': f'attachment; filename=manual-{lang}.csv'})

    def handle(confirm):
        if confirm:
            entry_write_guard()
        fields = {'account_id','currency','product','month','decisions','reason','compare_batch_id'}
        if confirm:
            fields.update(('confirmed','preview_token','receipt_only'))
        if (set(request.files) != {'file'} or len(request.files.getlist('file')) != 1
                or not set(request.form) <= fields or any(len(v) != 1 for _,v in request.form.lists())):
            raise CorrectionError("请上传一份标准 CSV 并核对选项。", "file")
        form = request.form.to_dict()
        if confirm and form.get('receipt_only', 'false') not in ('true','false'):
            raise CorrectionError("请核对批次回执请求。", 'receipt_only')
        try:
            decisions = json.loads(form.pop('decisions','[]'))
        except (ValueError, RecursionError):
            raise CorrectionError("请重新核对各行用途。", "decisions") from None
        current, bindings = root(), workspace_routes()
        data = request.files['file'].stream.read(4 * 1024 * 1024 + 1)
        try:
            with bindings.lock(current):
                bindings.publication.require(current, write=confirm)
                result = batch.process(current, bindings, _adapter(), _Receipts, data, form, decisions, confirm=confirm)
            return jsonify(result)
        except EntryError as exc:
            raise CorrectionError(str(exc), exc.field) from exc
        except OSError:
            raise CorrectionError("无法核实本次保存，请先查询原批次回执。", code='batch_uncertain', status=409) from None

    @bp.post('/entries/manual-csv/preview')
    def manual_csv_preview():
        return handle(False)

    @bp.post('/entries/manual-csv/confirm')
    def manual_csv_confirm():
        return handle(True)
