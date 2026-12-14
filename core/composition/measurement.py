"""Select the three durable measurement artefacts and the native loader."""
from functools import partial

from core.adapters.measurement_files import IssuanceMeasurementFiles, MeasurementFiles
from core.adapters.valuation_account_files import publish_recovered_chart as publish_valuation
from core.application import account_source_selection, measurement_runners


def _source_accounts(root):
    return {account for asset in account_source_selection.valid_assets(root)
            for account in account_source_selection.asset_accounts(asset)}


files = MeasurementFiles()
exchange = partial(measurement_runners.run_exchange, files=files, counterparty_sources=_source_accounts)
_issued_files = IssuanceMeasurementFiles()
measure_month = partial(measurement_runners.measure_month, files=_issued_files,
                        exchange=partial(exchange, files=_issued_files))
replay = partial(measurement_runners.run_all, files=files, exchange=exchange)
