"""NR7 test stand-ins (here, not in conftest.py: AlgoTrade's tests import their own helpers from `conftest`)."""
from nr7trader import broker


class Recorder:
    """Stands in for a function; records each call's first argument."""

    def __init__(self, result=True):
        self.calls, self.result = [], result

    def __call__(self, *a, **k):
        self.calls.append(a[0] if a else k)
        return self.result


class FakeKotak:
    """Order book stand-in behind broker.call: place / cancel / order_report."""

    def __init__(self):
        self.book, self.placed, self.cancelled, self.n = {}, [], [], 100
        self.fail_place = []      # BrokerError messages for the next place_order calls

    def __call__(self, method, **kw):
        if method == "order_report":
            return {"data": list(self.book.values())}
        if method == "place_order":
            if self.fail_place:
                raise broker.BrokerError(f"place_order failed: {self.fail_place.pop(0)}")
            self.n += 1
            oid = str(self.n)
            self.book[oid] = {"nOrdNo": oid, "ordSt": "open", "trdSym": kw["trading_symbol"],
                              "trnsTp": kw["transaction_type"], "qty": kw["quantity"], "fldQty": "0", "avgPrc": "0",
                              "rejRsn": ""}
            self.placed.append({**kw, "oid": oid})
            return {"nOrdNo": oid, "stat": "Ok", "stCode": 200}
        if method == "cancel_order":
            self.cancelled.append(kw["order_id"])
            self.book[kw["order_id"]]["ordSt"] = "cancelled"
            return {"stat": "Ok"}
        raise AssertionError(f"unexpected call {method}")

    def fill(self, oid, qty, price, status="complete"):
        self.book[oid].update(ordSt=status, fldQty=str(qty), avgPrc=str(price))
