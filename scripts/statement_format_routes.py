from functools import wraps

from flask import abort, jsonify, request

from core.adapters import format_store
from core.application import statement_formats as formats
from core.contracts.errors import WalletError


ERRORS = {
    'offline': '无法连接社区目录，请稍后重试。',
    'not_published': '暂时无法获取目录。',
    'unconfigured': '暂时无法获取目录。',
    'expired': '请刷新目录后再安装。',
    'stale': '格式已更新，请重新选择。',
    'withdrawn': '此版本已撤回，请选择其他版本。',
    'service_unavailable': '受限解析服务不可用，请检查应用安装。',
    'incompatible': '此格式需要新版 incake。',
    'size': '文件超过大小限制。',
    'storage': '格式未保存，请检查磁盘空间和权限。',
    'busy': '正在更新目录，请稍后重试。',
    'not_found': '未找到此格式，请刷新目录。',
}


def register(bp, get_root, workspace, recheck, guard, demo, wallet_error):
    def route(action='', *, method=None):
        def decorate(handler):
            @bp.route('/statement-formats' + action, methods=[method or ('POST' if action else 'GET')])
            @wraps(handler)
            def invoke():
                if demo():
                    abort(403, '演示环境不支持管理账单格式。')
                root, services = get_root(), workspace()
                try:
                    return handler(root, services)
                except WalletError as exc:
                    return wallet_error(exc)
                except format_store.StoreError as exc:
                    return jsonify(detail=ERRORS.get(exc.code, '无法验证账单格式，已保留原版本。'),
                                   code=exc.code), 409
            return invoke
        return decorate

    def read(root, services, snapshot=None):
        with services.lock(root):
            return jsonify(formats.directory(root, services.queries, snapshot))

    @route()
    def statement_format_directory(root, services):
        return read(root, services)

    @route('/refresh')
    def refresh_statement_formats(root, services):
        return read(root, services, format_store.refresh())

    @route('/install')
    def install_statement_format(root, services):
        pin = formats.selection(request.get_json(silent=True))
        return read(root, services, format_store.install(*pin))

    @route('/remove')
    def remove_statement_format(root, services):
        pin = formats.selection(request.get_json(silent=True))
        with services.lock(root):
            if conflict := recheck():
                return conflict
            return read(root, services, formats.remove(root, pin))

    def file_bytes(limit):
        if set(request.files) != {'file'} or len(request.files.getlist('file')) != 1:
            raise WalletError('请选择一个文件。', 'file')
        return request.files['file'].stream.read(limit + 1)

    @route('/trials', method='GET')
    def statement_trial_directory(root, services):
        return jsonify(formats.trial_directory())

    @route('/trial-preview')
    def trial_preview(root, services):
        data = file_bytes(4 * 1024 * 1024)
        if any(len(fields) != 1 for _, fields in request.form.lists()):
            raise WalletError('请核对提交内容。', 'file')
        if conflict := recheck():
            return conflict
        result = jsonify(formats.trial_preview(request.form.to_dict(), data))
        result.cache_control.no_store = True
        return result

    def csv_import(root, services, confirm):
        data = file_bytes(4 * 1024 * 1024)
        if (not (request.files['file'].filename or '').lower().endswith('.csv')
                or any(len(fields) != 1 for _, fields in request.form.lists())):
            raise WalletError('请选择一份 CSV 账单。', 'file')
        with services.lock(root):
            if conflict := recheck():
                return conflict
            services.assert_ready(root)
            services.publication.require(root, write=confirm, settle_stale=False)
            guard()
            reply = jsonify(formats.import_csv(root, request.form.to_dict(), data, services, confirm=confirm))
            reply.cache_control.no_store = True
            return reply, 201 if confirm else 200

    def registration(root, services, confirm):
        from core.contracts.statement_csv import StatementError
        from core.source_upload_state import UploadError
        if any(len(fields) != 1 for _, fields in request.form.lists()):
            raise WalletError('请核对提交内容。', 'file')
        data = file_bytes((8 if 'channel' in request.form else 4) * 1024**2)
        with services.lock(root):
            if conflict := recheck():
                return conflict
            services.assert_ready(root)
            services.publication.require(root, write=confirm, settle_stale=False)
            guard()
            try:
                reply = jsonify(services.register_statement(root, request.form.to_dict(),
                    request.files['file'].filename or '', data, services, confirm=confirm))
            except StatementError as exc:
                raise WalletError(str(exc), 'file', 409) from None
            except UploadError as exc:
                raise WalletError(str(exc), exc.field, exc.status) from None
            except OSError:
                raise WalletError('无法完成账单操作，请刷新并检查账本文件。', 'file', 409) from None
            reply.cache_control.no_store = True
            return reply, 201 if confirm else 200

    @route('/registration-preview')
    def registration_preview(root, services):
        return registration(root, services, False)

    @route('/registration-confirm')
    def registration_confirm(root, services):
        return registration(root, services, True)

    @route('/import-preview')
    def import_preview(root, services):
        return csv_import(root, services, False)

    @route('/import-confirm')
    def import_confirm(root, services):
        return csv_import(root, services, True)

    @route('/import')
    def import_statement_formats(root, services):
        data = file_bytes(32 * 1024 * 1024)
        return read(root, services, format_store.import_bundle(data))

    def preview(root, services, confirm):
        data = file_bytes(4 * 1024 * 1024)
        if any(len(fields) != 1 for _, fields in request.form.lists()):
            raise WalletError('请核对提交内容。', 'file')
        form = request.form.to_dict()
        selected = formats.read_selection(form, data, confirm)
        with services.lock(root):
            if conflict := recheck():
                return conflict
            services.assert_ready(root)
            services.publication.require(root, write=confirm, settle_stale=False)
            if confirm:
                guard()
            return jsonify(formats.check_or_link(root, form, data, selected, services.queries, confirm))

    @route('/preview')
    def preview_statement_format(root, services):
        return preview(root, services, False)

    @route('/confirm')
    def confirm_statement_format(root, services):
        return preview(root, services, True)

    @route('/stop')
    def stop_statement_format(root, services):
        with services.lock(root):
            if conflict := recheck():
                return conflict
            services.assert_ready(root)
            services.publication.require(root, write=True, settle_stale=False)
            guard()
            return jsonify(formats.stop(root, request.get_json(silent=True), services.queries))
