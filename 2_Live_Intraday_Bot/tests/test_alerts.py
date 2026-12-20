"""Telegram inbox and morning login reminders, without sending anything."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import alerts  # noqa: E402


class Inbox(unittest.TestCase):
    def test_reads_only_new_messages_from_my_chat(self):
        updates = [{"update_id": 5, "message": {"chat": {"id": 42}, "text": "old"}}]

        def fake_get(url, params, timeout):
            off = params["offset"]
            res = updates[-1:] if off == -1 else [u for u in updates if u["update_id"] >= off]
            return mock.Mock(json=lambda: {"result": res})
        with mock.patch.object(alerts.requests, "get", side_effect=fake_get):
            ib = alerts.TelegramInbox("t", "42")
            self.assertEqual(ib.new_texts(), [])                     # skips "old"
            updates += [{"update_id": 6, "message": {"chat": {"id": 7}, "text": "stranger"}},
                        {"update_id": 7, "message": {"chat": {"id": 42}, "text": "Request token updated"}}]
            self.assertEqual(ib.new_texts(), ["Request token updated"])
            self.assertEqual(ib.new_texts(), [])


class LoginReminders(unittest.TestCase):
    def test_reminders_and_calls_until_login(self):
        from datetime import datetime, timedelta
        import config as C
        import main
        t = [datetime(2026, 12, 3, 7, 0, tzinfo=C.IST)]
        msgs, calls = [], []

        class FakeCaller:
            enabled = True

            def call(self, text):
                calls.append(t[0])
        login_at = datetime(2026, 12, 3, 7, 52, tzinfo=C.IST)

        def fake_connect():
            if t[0] >= login_at:
                return ("kite", "k", "tok")
            raise RuntimeError("No login for today yet")

        def sleep(s):
            t[0] += timedelta(seconds=s)
        with mock.patch("auth.connect_existing", fake_connect):
            got = main.login_or_wait(lambda m, level="info": msgs.append(m), t[0].replace(hour=9, minute=25),
                                     FakeCaller(), clock=lambda: t[0], sleep=sleep)
        self.assertEqual(got[0], "kite")
        reminders = [m for m in msgs if m.startswith("LOGIN NEEDED")]
        self.assertEqual(len(reminders), 6)                     # 07:00, 07:10 ... 07:50
        self.assertEqual([c.strftime("%H:%M") for c in calls], ["07:30", "07:40", "07:50"])
        self.assertTrue(msgs[-1].startswith("LOGIN OK"))


    def test_reply_stops_calls(self):
        from datetime import datetime, timedelta
        import config as C
        import main
        t = [datetime(2026, 12, 3, 7, 0, tzinfo=C.IST)]
        msgs, calls = [], []

        class FakeCaller:
            enabled = True

            def call(self, text):
                calls.append(t[0])

        class FakeInbox:
            def new_texts(self):
                return ["Request token updated"] if t[0] >= datetime(2026, 12, 3, 7, 45, tzinfo=C.IST) else []

        def fake_connect():
            if t[0] >= datetime(2026, 12, 3, 8, 30, tzinfo=C.IST):
                return ("kite", "k", "tok")
            raise RuntimeError("No login for today yet")

        def sleep(s):
            t[0] += timedelta(seconds=s)
        with mock.patch("auth.connect_existing", fake_connect):
            got = main.login_or_wait(lambda m, level="info": msgs.append(m), t[0].replace(hour=9, minute=25),
                                     FakeCaller(), FakeInbox(), clock=lambda: t[0], sleep=sleep)
        self.assertEqual(got[0], "kite")
        self.assertEqual([c.strftime("%H:%M") for c in calls], ["07:30", "07:40"])
        self.assertEqual(len([m for m in msgs if m.startswith("LOGIN NEEDED")]), 5)   # 07:00 ... 07:40
        self.assertTrue(any(m.startswith("Got your reply") for m in msgs))


if __name__ == "__main__":
    unittest.main()
