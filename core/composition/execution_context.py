"""Named outer construction for data, code and optional original locations."""
from core.adapters import correction_process
from core.adapters.root_binding import FileRootBinding
from core.application.execution_context import bind_execution
from core.application.ports.root_binding import RootBinding


def workspace_context(root, code_root, month=None, stage=None, run_id=None, origin=None):
    return bind_execution(root, code_root, month, stage, run_id, origin, roots=FileRootBinding())


def candidate_runner(origin, preview_id, code_root, run_id, *, roots: RootBinding):
    """Bind the candidate's subprocess to the already admitted physical origin."""
    def run(root, month, stage, log):
        context = bind_execution(root, code_root, month, stage, run_id, origin, roots=roots)
        correction_process.run_candidate(context, preview_id, log)
    return run
