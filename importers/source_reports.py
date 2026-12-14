"""Wire individual source hooks to the diagnostics for their own job."""


def collector(reports, name):
    return reports.capture(name) if reports is not None else None
