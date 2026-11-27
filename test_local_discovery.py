import unittest

from local_discovery import decode_links


class LocalDiscoveryScopeTests(unittest.TestCase):
    def test_limits_large_lan_to_block_containing_local_address(self):
        result = decode_links([{"index": 5, "name": "Ethernet", "address": "172.20.13.23", "prefix": 16}])
        self.assertEqual(result[0]["local_subnet"], "172.20.0.0/16")
        self.assertEqual(result[0]["subnet"], "172.20.13.0/24")
        self.assertTrue(result[0]["partial"])

    def test_keeps_smaller_network_and_excludes_non_private_ranges(self):
        result = decode_links([
            {"index": 5, "name": "Ethernet", "address": "192.168.15.20", "prefix": 27},
            {"index": 6, "name": "Teste", "address": "8.8.8.8", "prefix": 24},
            {"index": 7, "name": "Local", "address": "169.254.15.20", "prefix": 16},
            {"index": 8, "name": "Prefixo misto", "address": "192.168.15.20", "prefix": 8},
        ])
        self.assertEqual([item["subnet"] for item in result], ["192.168.15.0/27"])
        self.assertFalse(result[0]["partial"])
