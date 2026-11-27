import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import storage


class TCPAlertsTests(unittest.TestCase):
    def test_three_consecutive_failures_and_first_success_close_one_alert(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(storage, "DATABASE", Path(directory) / "alerts.sqlite3"):
            storage.initialize()
            with storage.connect() as db:
                host_id = db.execute(
                    "INSERT INTO hosts(name, address, port) VALUES ('Local', '127.0.0.1', 8080)"
                ).lastrowid
            reading = {"icmp": "online", "latency_ms": 0.5, "loss_pct": 0, "detail": None}

            def check(tcp, second):
                with patch.object(storage, "timestamp", return_value=f"2026-11-25T12:00:{second:02d}.000+00:00"):
                    storage.save_check(host_id, {**reading, "tcp": tcp})

            for second, status in enumerate(("offline", "offline", "error", "offline", "offline")):
                check(status, second)
                self.assertEqual(storage.tcp_alerts(), [])

            check("offline", 5)
            opened = storage.tcp_alerts()[0]
            self.assertEqual(opened["icmp"], "online")
            self.assertTrue(opened["opened_at"].endswith("05.000+00:00"))
            self.assertIsNone(opened["recovered_at"])

            check("offline", 6)
            storage.initialize()
            check("error", 7)
            self.assertEqual(len(storage.tcp_alerts()), 1)
            self.assertIsNone(storage.tcp_alerts()[0]["recovered_at"])

            check("online", 8)
            check("online", 9)
            recovered = storage.tcp_alerts()
            self.assertEqual(len(recovered), 1)
            self.assertEqual(recovered[0]["id"], opened["id"])
            self.assertTrue(recovered[0]["recovered_at"].endswith("08.000+00:00"))

            for second in range(10, 13):
                check("offline", second)
            self.assertEqual(len(storage.tcp_alerts()), 2)
            self.assertIsNone(storage.tcp_alerts()[0]["recovered_at"])
