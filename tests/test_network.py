import unittest

from tests.base import SafeTestCase

from d6explorer.core import network
from d6explorer.core.location import Location

AVAHI = (
    "+;eth0;IPv4;NAS;_smb._tcp;local\n"
    "=;eth0;IPv6;Mein\\032NAS;_smb._tcp;local;nas.local;fe80::1;445;\n"
    "=;eth0;IPv4;Mein\\032NAS;_smb._tcp;local;nas.local;192.168.1.5;445;\n"
    "=;eth0;IPv4;B\\195\\188ro;_sftp-ssh._tcp;local;buero.local;192.168.1.6;22;\n"
    "=;eth0;IPv4;Drucker;_ipp._tcp;local;d.local;192.168.1.7;631;\n"
    "kaputt;zeile\n")


class NetworkTest(SafeTestCase):
    def test_avahi(self):
        found = network.parse_avahi(AVAHI)
        self.assertEqual([(s["name"], s["service"], s["address"]) for s in found],
                         [("Büro", "sftp", "192.168.1.6"), ("Mein NAS", "smb", "192.168.1.5")])

    def test_smbclient(self):
        output = "Disk|Fotos|Bilder\nDisk|print$|x\nIPC|IPC$|\nPrinter|HP|\nDisk|Daten|\ndo_connect: failed\n"
        self.assertEqual(network.parse_smbclient(output), [("Fotos", "Bilder"), ("Daten", "")])

    def test_urls_and_prompts(self):
        self.assertTrue(network.valid_url("smb://server/freigabe"))
        for bad in ("http://x", "smb://", "/lokal", "smb://a\nb"):
            self.assertFalse(network.valid_url(bad), bad)
        self.assertEqual(network.strip_password("sftp://ich:geheim@host/x"), "sftp://ich@host/x")
        self.assertEqual(network.detect_prompt("Authentication Required\nUser [ich]: "), "user")
        self.assertEqual(network.detect_prompt("Domain [WORKGROUP]: "), "domain")
        self.assertEqual(network.detect_prompt("Password: "), "password")
        self.assertEqual(network.detect_prompt("[1] Ja\n[2] Nein\nChoice: "), "choice")
        self.assertIsNone(network.detect_prompt("Mounting …"))
        self.assertEqual(network.parse_local_path("uri: x\nlocal path: /run/user/1/gvfs/a b\n"),
                         "/run/user/1/gvfs/a b")
        self.assertEqual(network.describe_gvfs("smb-share:server=nas,share=fotos"), "fotos auf nas")
        self.assertEqual(Location.parse("smb://nas/x").scheme, "network")

    def test_saved_places(self):
        network.save_place("NAS", "smb://nas/a")
        network.save_place("NAS neu", "smb://nas/a")
        self.assertEqual(network.load_places(), [{"name": "NAS neu", "url": "smb://nas/a"}])
        network.remove_place("smb://nas/a")
        self.assertEqual(network.load_places(), [])

    def test_no_network_access_in_tests(self):
        self.assertEqual(network.discover(), [])
        self.assertEqual(network.list_shares("nas.local"), [])
        self.assertIsNotNone(network.disconnect({"gvfs": False}))
        with self.assertRaises(PermissionError):
            network.disconnect({"gvfs": True, "path": "/run/user/0/gvfs/x"})


if __name__ == "__main__":
    unittest.main()
