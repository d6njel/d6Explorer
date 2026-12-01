import json
import subprocess
import unittest

from tests.base import SafeTestCase

from d6explorer.core import devices
from d6explorer.core.devices import DeviceError, eject, mount, parse_lsblk, unmount


def node(name, kind="part", fstype=None, size=10**9, mounts=(), children=(), **extra):
    return {"name": name, "path": f"/dev/{name}", "type": kind, "size": size, "fstype": fstype,
            "label": extra.get("label"), "partlabel": extra.get("partlabel"), "uuid": extra.get("uuid"),
            "mountpoints": list(mounts) or [None], "rm": extra.get("rm", False),
            "hotplug": extra.get("hotplug", False), "tran": extra.get("tran"), "model": None, "ro": False,
            "children": list(children)}


FIXTURE = json.dumps({"blockdevices": [
    node("sda", "disk", tran="usb", rm=True, hotplug=True, children=[
        node("sda1", fstype="vfat", label="STICK", size=16 * 10**9, mounts=["/run/media/x/STICK"])]),
    node("zram0", "disk", "swap", mounts=["[SWAP]"]),
    node("loop0", "loop", "squashfs", mounts=["/snap/x"]),
    node("nvme0n1", "disk", tran="nvme", children=[
        node("nvme0n1p1", fstype="vfat", size=629 * 10**6, mounts=["/boot/efi"]),
        node("nvme0n1p2", fstype="ext4", size=2 * 10**9, mounts=["/boot"]),
        node("nvme0n1p3", fstype="btrfs", size=900 * 10**9, mounts=["/home", "/"], uuid="u3"),
        node("nvme0n1p4", fstype="swap"),
        node("nvme0n1p5", fstype="ntfs", size=10**12, partlabel="Basic data partition"),
        node("nvme0n1p6", fstype="ext4", size=10**12),
        node("nvme0n1p7", fstype="ext4", size=32 * 10**6),
        node("nvme0n1p8", fstype=None),
        node("nvme0n1p9", fstype="crypto_LUKS", children=[
            node("luks-1", "crypt", "ext4", label="Geheim", mounts=["/mnt/geheim"])])])]})


class Runner:
    def __init__(self, results=None):
        self.calls, self.results = [], results or {}

    def __call__(self, args):
        action = args[1] if "udisksctl" in args[0] else "sync"
        self.calls.append([action, args[-1]])
        code, out, err = self.results.get(action, (0, "", ""))
        return subprocess.CompletedProcess(args, code, out, err)


class DevicesTest(SafeTestCase):
    def setUp(self):
        super().setUp()
        self.devices = {d.dev_path[5:]: d for d in parse_lsblk(FIXTURE)}

    def test_visibility_names_icons(self):
        self.assertEqual(sorted(self.devices), ["luks-1", "nvme0n1p3", "nvme0n1p5", "nvme0n1p6", "sda1"])
        names = {key: d.name for key, d in self.devices.items()}
        self.assertEqual(names["nvme0n1p3"], "Interner Speicher")
        self.assertEqual(names["sda1"], "STICK")
        self.assertEqual(names["nvme0n1p5"], "1,0 TB Datenträger (Windows/NTFS)")
        self.assertEqual(names["nvme0n1p6"], "1,0 TB Datenträger (Linux/ext4)")
        self.assertEqual(self.devices["nvme0n1p5"].short_name, "1,0 TB Windows")
        self.assertEqual(self.devices["sda1"].short_name, "STICK")
        stick = self.devices["sda1"]
        self.assertEqual((stick.icon, stick.drive_path, stick.transport), ("drive-removable-media-usb",
                                                                          "/dev/sda", "usb"))
        self.assertEqual(self.devices["luks-1"].drive_path, "/dev/nvme0n1")
        self.assertEqual(self.devices["nvme0n1p6"].icon, "drive-harddisk")
        self.assertTrue(self.devices["nvme0n1p3"].is_system)
        self.assertEqual(self.devices["nvme0n1p3"].mountpoint, "/")
        self.assertEqual(parse_lsblk(FIXTURE)[0].name, "Interner Speicher")

    def test_generic_and_identical_names(self):
        generic = "Basic data partition"
        text = json.dumps({"blockdevices": [node("sdb", "disk", children=[
            node("sdb1", fstype="ntfs", size=500 * 10**9, partlabel=generic),
            node("sdb2", fstype="ntfs", size=500 * 10**9, partlabel=generic),
            node("sdb3", fstype="vfat", size=200 * 10**6, partlabel="EFI System Partition"),
            node("sdb4", fstype="zfs_member", size=10**12),
            node("sdb5", fstype="ntfs", size=10**12, label="Fotos", partlabel=generic)])]})
        found = {d.dev_path[5:]: d for d in parse_lsblk(text)}
        self.assertEqual(found["sdb1"].name, "500,0 GB Datenträger (Windows/NTFS) 1")
        self.assertEqual(found["sdb2"].short_name, "500,0 GB Windows 2")
        self.assertEqual(found["sdb3"].name, "200,0 MB Datenträger (FAT32)")
        self.assertEqual(found["sdb4"].short_name, "1,0 TB zfs_member")
        self.assertEqual(found["sdb5"].name, "Fotos")
        self.assertEqual(len({d.short_name for d in found.values()}), len(found))

    def test_eject_order(self):
        runner = Runner()
        message = eject(self.devices["sda1"], runner)
        self.assertEqual(runner.calls, [["sync", "/run/media/x/STICK"], ["unmount", "/dev/sda1"],
                                        ["power-off", "/dev/sda"]])
        self.assertEqual(message, "„STICK“ kann jetzt sicher entfernt werden.")

    def test_eject_busy(self):
        runner = Runner({"unmount": (1, "", "Error unmounting: target is busy")})
        with self.assertRaises(DeviceError) as caught:
            eject(self.devices["sda1"], runner)
        self.assertEqual(str(caught.exception), devices.BUSY_TEXT)
        self.assertNotIn("power-off", [c[0] for c in runner.calls])

    def test_power_off_failure_is_reported_honestly(self):
        message = eject(self.devices["sda1"], Runner({"power-off": (1, "", "Fehler X")}))
        self.assertIn("nicht abschalten", message)
        self.assertNotIn("sicher entfernt", message)

    def test_internal_and_system(self):
        runner = Runner()
        self.assertEqual(eject(self.devices["luks-1"], runner), "„Geheim“ wurde ausgehängt.")
        self.assertNotIn("power-off", [c[0] for c in runner.calls])
        with self.assertRaises(DeviceError):
            unmount(self.devices["nvme0n1p3"], runner)

    def test_mount(self):
        device = self.devices["nvme0n1p6"]
        runner = Runner({"mount": (0, "Mounted /dev/nvme0n1p6 at /run/media/x/Neu Platte\n", "")})
        self.assertEqual(mount(device, runner), "/run/media/x/Neu Platte")
        with self.assertRaises(DeviceError) as caught:
            mount(device, Runner({"mount": (1, "", "GDBus.Error:NotAuthorized")}))
        self.assertIn("Keine Berechtigung", str(caught.exception))

    def test_real_actions_blocked_in_tests(self):
        for action in (mount, unmount, eject):
            with self.assertRaises(PermissionError):
                action(self.devices["sda1"])

    def test_real_listing_is_read_only(self):
        self.assertIsInstance(devices.list_devices(), list)


if __name__ == "__main__":
    unittest.main()
