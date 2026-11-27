import asyncio
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import dns.message
import dns.rrset

import device_identity
import inventory
import storage


class DeviceIdentityTests(unittest.TestCase):
    def test_uses_most_specific_prefix_and_ignores_private_mac(self):
        vendors = {"001122": "Large", "0011223": "Medium", "001122334": "Small", "021122": "Wrong"}
        self.assertEqual(device_identity.vendor_for("00:11:22:33:44:55", vendors), "Small")
        self.assertEqual(device_identity.vendor_for("00:11:22:30:00:00", vendors), "Medium")
        self.assertIsNone(device_identity.vendor_for("02:11:22:33:44:55", vendors))

    def test_mdns_accepts_a_matching_ptr_reply_from_the_device(self):
        address = "192.168.10.42"

        class ReplySocket:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def bind(self, target):
                self.assertion = target

            def setsockopt(self, *args):
                pass

            def settimeout(self, *args):
                pass

            def sendto(self, packet, target):
                query = dns.message.from_wire(packet)
                response = dns.message.make_response(query)
                response.answer.append(dns.rrset.from_text(query.question[0].name, 10, "IN", "PTR", "printer.local."))
                self.packet = response.to_wire()
                self.replies = iter((("192.168.10.11", 5353), (address, 5353)))

            def recvfrom(self, _limit):
                return self.packet, next(self.replies)

        with patch.object(socket, "socket", return_value=ReplySocket()):
            self.assertEqual(device_identity.reverse_mdns(address, "192.168.10.2"), "printer.local")

    def test_drops_old_dns_results_when_ip_changes(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(storage, "DATABASE", Path(folder) / "identity.sqlite3"):
            inventory.initialize()
            key = "1/192.168.10.0/24"
            device = {"mac": "00:11:22:33:44:55", "address": "192.168.10.42"}
            inventory.record_scan(key, [device], "2026-11-26T12:00:00+00:00")
            stale = inventory.identity_targets(key, "")[0]
            inventory.save_identity(stale, "printer.lan", "DNS")
            self.assertEqual(inventory.snapshot(key)["devices"][0]["hostname"], "printer.lan")

            inventory.record_scan(key, [{**device, "address": "192.168.10.43"}], "2026-11-26T12:01:00+00:00")
            inventory.save_identity(stale, "wrong-name.lan", "DNS")
            self.assertIsNone(inventory.snapshot(key)["devices"][0]["hostname"])
            self.assertEqual(len(inventory.identity_targets(key, "")), 1)


class BackgroundIdentityTests(unittest.IsolatedAsyncioTestCase):
    async def test_name_arrives_after_initial_snapshot(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(storage, "DATABASE", Path(folder) / "worker.sqlite3"):
            inventory.initialize()
            key = "2/192.168.1.0/24"
            inventory.record_scan(key, [{"mac": "00:11:22:33:44:55", "address": "192.168.1.10"}], storage.timestamp())
            lookup = device_identity.IdentityLookup()
            release = asyncio.Event()

            async def reverse_dns(_):
                await release.wait()
                return "estacao.lan"

            with patch.object(device_identity, "reverse_dns", reverse_dns):
                lookup.queue(key, "192.168.1.2")
                self.assertTrue(lookup.snapshot(key)["identity_pending"])
                self.assertIsNone(lookup.snapshot(key)["devices"][0]["hostname"])
                release.set()
                await lookup.tasks[key]

            device = lookup.snapshot(key)["devices"][0]
            self.assertEqual((device["hostname"], device["hostname_source"]), ("estacao.lan", "DNS"))
