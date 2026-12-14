"""Compatibility functions for the original measurement and replay imports."""
from core.application.measurement_runners import ENGINE_ORDER, EngineError


def measure_month(root, through):
    from core.composition.measurement import measure_month as measure

    return measure(root, through)


def run_all(root, month, engines=ENGINE_ORDER):
    from core.composition.measurement import replay

    return replay(root, month, engines)
