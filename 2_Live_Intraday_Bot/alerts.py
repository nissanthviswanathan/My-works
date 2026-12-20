"""Logging setup and Telegram: alerts to you (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID), reading your replies, and
optional wake-up phone calls through CallMeBot's free Telegram call API (CALLMEBOT_TELEGRAM_USER). All in env/.env."""
import logging
import queue
import threading
import time
from logging.handlers import TimedRotatingFileHandler

import requests

log = logging.getLogger("orb")


def setup_logging(log_dir):
    log_dir.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fh = TimedRotatingFileHandler(log_dir / "orb_live.log", when="midnight", backupCount=60, encoding="utf8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    root.handlers[:] = [fh, sh]
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("kiteconnect").setLevel(logging.WARNING)


class Alerter:
    """alert(msg, level) logs the message and, if Telegram is configured, sends it without blocking."""

    def __init__(self, token="", chat=""):
        self.token = (token or "").strip()
        self.chat = (chat or "").strip()
        self.q = queue.Queue()
        if self.enabled:
            threading.Thread(target=self._worker, daemon=True).start()

    @property
    def enabled(self):
        return bool(self.token and self.chat)

    def __call__(self, msg, level="info"):
        {"info": log.info, "warn": log.warning, "critical": log.critical}.get(level, log.info)(msg)
        if self.enabled:
            prefix = {"warn": "⚠️ ", "critical": "🚨 "}.get(level, "")
            self.q.put(prefix + "ORB: " + msg)

    def send(self, text):
        """Send text as it is (no log line), e.g. a P&L report."""
        if self.enabled:
            self.q.put(text)

    def _worker(self):
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        while True:
            text = self.q.get()
            try:
                requests.post(url, data={"chat_id": self.chat, "text": text[:4000]}, timeout=10)
            except Exception as e:  # noqa: BLE001
                log.warning("telegram send failed: %s", type(e).__name__)

    def flush(self, timeout=8):
        end = time.time() + timeout
        while not self.q.empty() and time.time() < end:
            time.sleep(0.2)


class TelegramInbox:
    """Reads the messages you send to the bot (only from TELEGRAM_CHAT_ID). Messages sent before the
    inbox was opened are ignored."""

    def __init__(self, token="", chat=""):
        self.token = (token or "").strip()
        self.chat = str(chat or "").strip()
        self.offset = None

    @property
    def enabled(self):
        return bool(self.token and self.chat)

    def _get(self, offset, timeout=0):
        r = requests.get(f"https://api.telegram.org/bot{self.token}/getUpdates",
                         params={"offset": offset, "timeout": timeout, "allowed_updates": '["message"]'},
                         timeout=timeout + 10)
        return r.json().get("result", [])

    def new_texts(self):
        """Texts you sent since the last call. The first call only skips past old messages."""
        if not self.enabled:
            return []
        try:
            if self.offset is None:
                old = self._get(-1)
                self.offset = (old[-1]["update_id"] + 1) if old else 0
                return []
            out = []
            for u in self._get(self.offset):
                self.offset = u["update_id"] + 1
                m = u.get("message") or {}
                if str((m.get("chat") or {}).get("id")) == self.chat and m.get("text"):
                    out.append(m["text"])
            return out
        except Exception as e:  # noqa: BLE001
            log.warning("telegram read failed: %s", type(e).__name__)
            return []


class Caller:
    """Phone call through CallMeBot's free Telegram call API: your Telegram app rings and a voice reads the text.
    Needs CALLMEBOT_TELEGRAM_USER (your Telegram @username) in env/.env. Runs in the background."""
    URL = "https://api.callmebot.com/start.php"

    def __init__(self, user=""):
        u = (user or "").strip()
        self.user = ("@" + u.lstrip("@")) if u else ""

    @property
    def enabled(self):
        return bool(self.user)

    def call(self, text):
        if self.enabled:
            threading.Thread(target=self._call, args=(text,), daemon=True).start()

    def _call(self, text):
        try:
            r = requests.get(self.URL, params={"user": self.user, "text": text, "lang": "en-IN-Standard-A",
                                               "rpt": 3}, timeout=60)
            log.info("phone call requested (HTTP %s)", r.status_code)
            return r.status_code
        except Exception as e:  # noqa: BLE001
            log.warning("phone call failed: %s", type(e).__name__)
            return None
