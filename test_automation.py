import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import automation
import inventory
import local_discovery
import storage

LINK = {"id": "13-192.168.50.10", "address": "192.168.50.10", "subnet": "192.168.50.0/24"}
KEY = inventory.network_key(LINK)
DEVICE = {"mac": "00:11:22:33:44:55", "address": "192.168.50.20"}


class AutomationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        database = patch.object(storage, "DATABASE", Path(self.folder.name) / "test.sqlite3")
        database.start()
        self.addCleanup(database.stop)
        storage.initialize()
        inventory.initialize()
        automation.initialize()

    async def test_preferences_persist_and_pause_prevents_due_scan(self):
        automation.set_scan_preferences(KEY, True, 5)
        self.assertEqual(automation.due_networks(), [KEY])
        automation.record_attempt(KEY)
        self.assertEqual(automation.due_networks(), [])
        with storage.connect() as db:
            db.execute("UPDATE network_scan_schedules SET last_attempt = ? WHERE network = ?",
                       ((datetime.now(timezone.utc) - timedelta(minutes=6)).isoformat(), KEY))
        self.assertEqual(automation.due_networks(), [KEY])
        automation.set_scan_preferences(KEY, False, 5)
        automation.initialize()
        self.assertEqual(automation.due_networks(), [])
        self.assertFalse(automation.scan_preferences(KEY)["enabled"])
        automation.set_scan_preferences(KEY, True, 10)
        self.assertEqual(automation.due_networks(), [KEY])

    async def test_manual_and_scheduled_scan_share_lock_and_new_device_notice(self):
        identity = Mock()
        notifications = Mock()
        scans = automation.ScanCoordinator(identity, notifications)
        automation.set_scan_preferences(KEY, True, 5)
        release = asyncio.Event()

        async def scan(_link, _networks):
            await release.wait()
            return {"devices": [DEVICE], "updated_at": storage.timestamp(), "subnet": LINK["subnet"]}

        with patch.object(local_discovery, "links", AsyncMock(return_value=[LINK])), patch.object(local_discovery, "scan", scan):
            worker = asyncio.create_task(scans.scan(key=KEY))
            await asyncio.sleep(0)
            self.assertTrue(scans.state(KEY)["scanning"])
            with self.assertRaises(automation.ScanBusy):
                await scans.scan(network_id=LINK["id"])
            release.set()
            await worker
            self.assertEqual(notifications.publish.call_count, 1)

            device = inventory.snapshot(KEY)["devices"][0]
            self.assertFalse(device["recognized"])
            self.assertTrue(inventory.set_recognized(device["id"], True))
            await scans.scan(network_id=LINK["id"])
            self.assertEqual(notifications.publish.call_count, 1)
            self.assertTrue(inventory.snapshot(KEY)["devices"][0]["recognized"])

            moved = {"mac": DEVICE["mac"], "address": "192.168.50.21"}
            inventory.record_scan(KEY, [moved], storage.timestamp())
            self.assertTrue(inventory.snapshot(KEY)["devices"][0]["recognized"])

        with patch.object(local_discovery, "links", AsyncMock(return_value=[])):
            with self.assertRaises(automation.NetworkUnavailable):
                await scans.scan(key=KEY)
        self.assertTrue(inventory.snapshot(KEY)["devices"][0]["present"])
        self.assertTrue(scans.state(KEY)["last_error"])

    async def test_notification_preferences_and_dispatch(self):
        notifications = automation.Notifications()
        with patch.object(automation, "notification_supported", return_value=True), patch.object(automation, "show_windows_toast") as toast:
            notifications.publish("Disabled", "No toast")
            self.assertEqual(notifications.queue.qsize(), 0)
            automation.set_notifications(True)
            notifications.publish("NetPulse", "Novo aparelho")
            worker = asyncio.create_task(notifications.worker())
            await asyncio.wait_for(notifications.queue.join(), 2)
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
            toast.assert_called_once_with("NetPulse", "Novo aparelho")
            automation.initialize()
            self.assertTrue(automation.notifications_enabled())
