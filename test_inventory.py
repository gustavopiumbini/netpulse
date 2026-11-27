import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import inventory
import storage


class InventoryTests(unittest.TestCase):
    def test_tracks_changes_and_preserves_alias_and_first_observation(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(storage, "DATABASE", Path(folder) / "test.sqlite3"):
            inventory.initialize()
            network = "5/192.168.1.0/24"
            one = {"mac": "02:00:00:00:00:01", "address": "192.168.1.12"}
            two = {"mac": "02:00:00:00:00:02", "address": "192.168.1.20"}
            start, second, third = ("2026-11-25T12:0" + str(n) + ":00+00:00" for n in range(3))
            inventory.record_scan(network, [one, two], start)
            self.assertTrue(inventory.set_alias(inventory.snapshot(network)["devices"][0]["id"], "Estação"))
            moved = {**one, "address": "192.168.1.13"}
            inventory.record_scan(network, [moved], second)
            inventory.record_scan(network, [moved, two], third)
            result = inventory.snapshot(network)
            self.assertEqual(result["last_scan"], third)
            device = next(device for device in result["devices"] if device["mac"] == one["mac"])
            self.assertEqual((device["alias"], device["first_seen"], device["last_seen"]), ("Estação", start, third))
            self.assertEqual([event["kind"] for event in result["events"]], ["returned", "not_seen", "ip_changed", "new", "new"])
            self.assertEqual(inventory.snapshot("6/192.168.1.0/24")["devices"], [])
