"""Wise CSV is an auxiliary original; Wise API remains the cash source."""
from pathlib import Path
import re
from importers.ingestion import Importer as BaseImporter
from core.wise_funding_csv import VERSION,read


class Importer(BaseImporter):
    def identify(self,filepath):
        return bool(re.fullmatch(r'wise-funding-[0-9]{4}-[0-9]{2}-[0-9]{1,2}\.csv',Path(filepath).name))
    def account(self,filepath):return ''
    def extract(self,filepath,existing=None):
        read(filepath)
        return []
