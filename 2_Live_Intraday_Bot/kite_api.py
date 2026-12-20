"""Runs Kite REST calls in background threads, rate-limited, and posts results to the main queue."""
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests
from kiteconnect import exceptions as kex

import config as C

log = logging.getLogger("orb.api")


class RateLimiter:
    def __init__(self, per_sec):
        self.gap = 1.0 / per_sec
        self.next = 0.0
        self.lock = threading.Lock()

    def wait(self):
        with self.lock:
            now = time.monotonic()
            t = max(now, self.next)
            self.next = t + self.gap
        if t > now:
            time.sleep(t - now)


def is_uncertain(err):
    """True when we cannot tell whether the broker acted (timeouts, dropped connections, 5xx)."""
    if isinstance(err, (requests.exceptions.ConnectionError, requests.exceptions.Timeout, kex.NetworkException)):
        return True
    if isinstance(err, kex.GeneralException) and getattr(err, "code", 0) >= 500:
        return True
    return False


class KiteApi:
    def __init__(self, kite, out_queue):
        self.kite, self.q = kite, out_queue
        self.pool = ThreadPoolExecutor(C.API_WORKERS, thread_name_prefix="kite")
        self.order_rl = RateLimiter(C.ORDER_RATE_PER_SEC)
        self.api_rl = RateLimiter(C.API_RATE_PER_SEC)

    def submit(self, req):
        self.pool.submit(self._run, req)

    def _call(self, req):
        k, p = self.kite, dict(req.get("params") or {})
        kind = req["kind"]
        if kind == "place":
            self.order_rl.wait()
            return k.place_order(variety=k.VARIETY_REGULAR, **p)
        if kind == "modify":
            self.order_rl.wait()
            oid = p.pop("order_id")
            return k.modify_order(variety=k.VARIETY_REGULAR, order_id=oid, **p)
        if kind == "cancel":
            self.order_rl.wait()
            return k.cancel_order(variety=k.VARIETY_REGULAR, order_id=p["order_id"])
        self.api_rl.wait()
        if kind == "orders":
            return k.orders()
        if kind == "positions":
            return k.positions()
        raise ValueError(kind)

    def _run(self, req):
        try:
            res = self._call(req)
            self.q.put(("api", (req, res, None, False)))
        except Exception as e:  # noqa: BLE001 - every failure must reach the engine
            unc = is_uncertain(e)
            if req["kind"] in ("orders", "positions"):
                log.warning("%s poll failed: %s", req["kind"], e)
            self.q.put(("api", (req, None, e, unc)))
        except BaseException:
            raise

    def shutdown(self):
        self.pool.shutdown(wait=False, cancel_futures=True)
