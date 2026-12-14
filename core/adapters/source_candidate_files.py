""

from dataclasses import dataclass
from pathlib import Path

from core import candidate_book, source_evidence
from core.adapters.json_files import atomic_json
from core.adapters.wise_original_records import RELATIVE_PATH as WISE_EVIDENCE, write_candidate
from core.contracts import source_evidence as paths
from core.contracts.period import correction_month


@dataclass(frozen=True)
class StagedSourceFiles:
    root: Path
    extracted: Path
    month: str

    @classmethod
    def stage(cls, root, month, work, output, *, require_ledger=True):
        correction_month(month)
        original = Path(root).resolve()
        work = Path(work).resolve()
        output = Path(output).resolve()
        candidate = work / "candidate"
        filename = f"extracted-{month}.bean"
        if (work.is_relative_to(original) or output != work / filename
                or candidate.resolve() != candidate or candidate.exists()):
            raise paths.error("识别候选输出位置无法核实。")
        candidate_book.copy_inputs(original, candidate, require_ledger=require_ledger)
        target = candidate / "ledger" / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(output.read_bytes())
        return cls(candidate, target, month)

    def _artifact_path(self, name):
        path = self.root / name
        if not path.is_relative_to(self.root) or path.resolve() != path:
            raise paths.error("识别候选发布文件位置无法核实。")
        return path

    def save_index(self, index):
        relative = paths.index_path(self.root, self.month).relative_to(self.root)
        extracted = self._artifact_path(self.extracted.relative_to(self.root))
        destination = self._artifact_path(relative)
        index["aggregate"] = source_evidence.file_digest(extracted)
        atomic_json(destination, index)

    def save_wise_evidence(self, document):
        self._artifact_path(WISE_EVIDENCE)
        write_candidate(self.root, document)

    def publication_bytes(self, *, scoped):
        month = self.month
        names = [f"ledger/extracted-{month}.bean", f"review/{month}.yaml",
                 f"review/{month}-matching.yaml", f"review/{month}-alipayhk.yaml",
                 f"review/{month}-enrich.yaml", WISE_EVIDENCE]
        if scoped:
            names.insert(1, f"{paths.INDEX_DIR}/{month}.json")
        artifacts = {name: self._artifact_path(name) for name in names}
        return {name: path.read_bytes() if path.is_file() else None for name, path in artifacts.items()}
