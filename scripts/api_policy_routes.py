"""HTTP policy, amendment recovery, and initial policy freeze."""
from flask import abort, jsonify, request

from core.application.account_booking import BookingError
from core.application.policy_changes import ChangeError, Conflict, PolicyError


def mount(blueprint):
    """Register the policy endpoints on the shared blueprint for each app."""
    @blueprint.record
    def register(state):
        policy = state.options["policy"]
        root = state.options["resolve_root"]

        def get_policy():
            try:
                return jsonify(policy.snapshot(root(), month=request.args.get("month")))
            except ChangeError as error:
                abort(400, str(error))

        def post_policy_preview():
            body = request.get_json(silent=True) or {}
            try:
                return jsonify(policy.preview(root(), body))
            except ChangeError as error:
                abort(400, str(error))

        def put_policy():
            body = request.get_json(silent=True) or {}
            if not isinstance(body, dict):
                abort(400, "请提交政策修订对象")
            physical = root()
            try:
                return jsonify(policy.append(
                    physical, body.get("rev"), body.get("amendment") or {},
                    confirm_restate=body.get("confirm_restate", False)))
            except Conflict as error:
                return jsonify(error="Conflict", reason="conflict", rev=str(error),
                               doc=policy.snapshot(physical)), 409
            except ChangeError as error:
                abort(400, str(error))

        def get_policy_recovery():
            return jsonify(policy.recovery_status(root()))

        def post_policy_recovery():
            body = request.get_json(silent=True)
            if not isinstance(body, dict) or set(body) != {"token"}:
                abort(400, "请只提交当前待完成修订的识别码。")
            try:
                return jsonify(policy.recover(root(), body["token"]))
            except ChangeError as error:
                abort(400, str(error))

        def post_booking_genesis():
            body = request.get_json(silent=True) or {}
            try:
                return jsonify(policy.freeze_genesis(root(), body.get("month")))
            except BookingError as error:
                return jsonify(error="Bad Request", detail=str(error), field=error.field), 400
            except PolicyError as error:
                return jsonify(error="Bad Request", detail=str(error), field="policy"), 400

        state.add_url_rule("/policy", view_func=get_policy, methods=["GET"])
        state.add_url_rule("/policy/preview", view_func=post_policy_preview, methods=["POST"])
        state.add_url_rule("/policy", view_func=put_policy, methods=["PUT"])
        state.add_url_rule("/policy/recovery", view_func=get_policy_recovery, methods=["GET"])
        state.add_url_rule("/policy/recovery", view_func=post_policy_recovery, methods=["POST"])
        state.add_url_rule("/booking/genesis", view_func=post_booking_genesis, methods=["POST"])
