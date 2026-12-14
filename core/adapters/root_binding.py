"""Filesystem root binding. Read memo payload stays Path for existing readers."""
import os
from pathlib import Path
from core.contracts import request_memo
from core.contracts.root_values import RootLocation


class FileRootBinding:
    def read_root(self,requested):
        path=request_memo.memo('resolved',str(requested),lambda:Path(requested).resolve())
        return RootLocation(path,os.path.normcase(str(path)))

    def fresh_root(self,requested):
        path=Path(requested).resolve()
        return RootLocation(path,os.path.normcase(str(path)))
