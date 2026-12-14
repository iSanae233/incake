"""Version an accounting implementation correction independently of policy.

Missing markers mean legacy v1, including all old frozen archive inputs. A
reviewed correction installs v2 without changing a policy's frozen baseline.
"""
from core.adapters.accounting_engine_state import PATH, install, of_root
