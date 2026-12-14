"""Journal records, ordered by field to preserve existing integrations."""
from collections import namedtuple
from builtins import sorted as list_sort
from enum import Enum
from .amount import Amount
from .position import Cost, CostSpec, Position
from .number import D, MISSING

EMPTY_SET = frozenset()
Booking = Enum("Booking", {name: name for name in
                          "STRICT STRICT_WITH_SIZE NONE AVERAGE FIFO LIFO HIFO".split()})
Open = namedtuple("Open", "meta date account currencies booking")
Close = namedtuple("Close", "meta date account")
Commodity = namedtuple("Commodity", "meta date currency")
Balance = namedtuple("Balance", "meta date account amount tolerance diff_amount")
Pad = namedtuple("Pad", "meta date account source_account")
Price = namedtuple("Price", "meta date currency amount")
Posting = namedtuple("Posting", "account units cost price flag meta")
Transaction = namedtuple("Transaction", "meta date flag payee narration tags links postings")
TxnPosting = namedtuple("TxnPosting", "txn posting")
Custom = namedtuple("Custom", "meta date type values")
Note = namedtuple("Note", "meta date account comment tags links")
Event = namedtuple("Event", "meta date type description")
Document = namedtuple("Document", "meta date account filename tags links")
Query = namedtuple("Query", "meta date name query_string")
Directive = Open | Close | Commodity | Balance | Pad | Price | Transaction | Custom | Note | Event | Document | Query
Entries = list[Directive]
Account = str
Currency = str


def new_metadata(filename, lineno, kvlist=None):
    result = {"filename": filename, "lineno": lineno}
    if kvlist:
        result.update(kvlist)
    return result


def entry_sortkey(entry):
    return entry.date, {Open: -2, Balance: -1, Document: 1, Close: 2}.get(type(entry), 0), entry.meta.get("lineno", 0)


def sorted(entries):
    return list_sort(entries, key=entry_sortkey)
