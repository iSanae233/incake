"""Per-document settings for unbooked journal input."""
from copy import deepcopy
from decimal import Decimal

from ..core import data, display_context


OPTIONS_DEFAULTS = {
    'filename': None, 'title': 'Beancount', 'include': [], 'plugin': [],
    'documents': [], 'operating_currency': [], 'booking_method': data.Booking.STRICT,
    'tolerance_multiplier': Decimal('0.5'), 'inferred_tolerance_multiplier': Decimal('0.5'),
    'inferred_tolerance_default': {}, 'infer_tolerance_from_cost': False,
    'use_precise_interpolation': False, 'display_precision': {}, 'render_commas': False,
    'plugin_processing_mode': 'default', 'insert_pythonpath': False,
    'name_assets': 'Assets', 'name_liabilities': 'Liabilities', 'name_equity': 'Equity',
    'name_income': 'Income', 'name_expenses': 'Expenses',
    'account_previous_balances': 'Opening-Balances', 'account_previous_earnings': 'Earnings:Previous',
    'account_previous_conversions': 'Conversions:Previous', 'account_current_earnings': 'Earnings:Current',
    'account_current_conversions': 'Conversions:Current', 'account_unrealized_gains': 'Earnings:Unrealized',
    'account_rounding': None, 'conversion_currency': 'NOTHING',
    'long_string_maxlines': 64, 'allow_pipe_separator': False,
    'allow_deprecated_none_for_tags_and_links': False, 'commodities': set(), 'input_hash': '',
}


def defaults(filename):
    return dict(deepcopy(OPTIONS_DEFAULTS), filename=filename, dcontext=display_context.DisplayContext())


def set_option(options, name, value):
    if name not in OPTIONS_DEFAULTS or name in ('filename', 'include', 'plugin', 'commodities', 'input_hash'):
        raise ValueError(f'Invalid journal option: {name}')
    previous = options[name]
    if name == 'booking_method':
        options[name] = data.Booking(value)
    elif name == 'plugin_processing_mode':
        if value not in ('default', 'raw'):
            raise ValueError('Invalid plugin processing mode')
        options[name] = value
    elif isinstance(previous, bool):
        if value.lower() not in ('true', 'false', '1', '0', 'on', 'off'):
            raise ValueError(f'Expected a boolean option: {name}')
        options[name] = value.lower() in ('true', '1', 'on')
    elif isinstance(previous, list):
        previous.append(value)
    elif isinstance(previous, dict):
        key, text = value.split(':', 1)
        number = Decimal(text)
        if not number.is_finite() or number < 0 or not key:
            raise ValueError(f'Invalid setting for {name}')
        previous[key] = number
    elif isinstance(previous, Decimal):
        number = Decimal(value)
        if not number.is_finite() or number < 0:
            raise ValueError(f'Invalid tolerance: {name}')
        options['tolerance_multiplier'] = options['inferred_tolerance_multiplier'] = number
    elif isinstance(previous, int):
        options[name] = int(value)
    else:
        options[name] = value
