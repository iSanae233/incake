"""URL and legacy-navigation presentation from explicit action identities."""
from dataclasses import dataclass
from urllib.parse import urlencode

STEP_LABELS = ("账单与取数", "核对与入账", "月末结账")
SOURCE_LABELS = {
    "identify": "识别已上传资料", "fetch": "读取在线来源", "upload": "上传缺少的账单",
    "update": "更新来源识别", "retry": "重试失败来源", "connection": "配置来源连接",
}


@dataclass(frozen=True)
class Routes:
    base: str
    steps: dict
    review: str
    balances: str
    journal: str
    reports: str
    recovery: str


def routes(month):
    base = f"/app/month/{month}"
    hrefs = {step: f"{base}?step={step}" for step in (1, 2, 3)}
    return Routes(base, hrefs, hrefs[2] + "#rv-head", hrefs[2] + "#rv-balances",
        f"/app/statements?month={month}&journal=1#stmt-journal",
        f"/app/statements?month={month}", "/app/book-corrections")


def review_href(month, target):
    route = routes(month)
    if target == "investment_funding":
        return f"/app/portfolio?month={month}#investment-reward-evidence"
    if target in ("apply_investment_funding", "presentation_review"):
        return route.steps[3] + "#month-review-issues"
    return {"balances": route.balances, "review": route.review}[target]


def source_action(row, kind, route):
    identity = "source_" + kind + "_" + row["id"]
    href = route.steps[1] + "&" + urlencode({"source_id": row["id"]})
    if kind == "connection":
        href = "/app/setup#credentials-" + row["channel_id"]
    return identity, SOURCE_LABELS[kind], href


def render_steps(plan, route):
    return [dict(step=i, label=STEP_LABELS[i-1], status=plan.statuses[i-1], summary=plan.summaries[i-1],
                 href=route.steps[i], viewable=True, primary_action=plan.primary[i-1]) for i in (1, 2, 3)]


def legacy_goto(action):
    if action["stage"]:
        return "month"
    return {"upload": "upload", "preview": "corrections", "recover": "corrections",
            "reports": "statements", "view_entries": "statements",
            "review": "review", "balances": "review"}.get(action["id"], "month")


def run_href(route, run_id):
    return route.base + "?" + urlencode({"step": 1, "run_id": run_id})
