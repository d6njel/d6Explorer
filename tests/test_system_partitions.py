import json
import unittest

from d6explorer.core import devices

EFI = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
MSR = "e3c9e316-0b5c-4db8-817d-f92df00215ae"
RECOVERY = "de94bba4-06d1-4d40-a16a-bfd50179d6ac"
DATA = "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7"
LINUX = "0fc63daf-8483-4772-8e79-3d69d8477de4"


def part(name, fstype, parttype, mounts=(), size=10**9):
    return {"path": "/dev/" + name, "type": "part", "fstype": fstype, "parttype": parttype,
            "size": size, "mountpoints": list(mounts)}


def disk(name, *children, **extra):
    return {"path": "/dev/" + name, "type": "disk", "size": 10**12, "children": list(children), **extra}


class SystemPartitionTest(unittest.TestCase):
    def test_classification(self):
        text = json.dumps({"blockdevices": [
            disk("win", part("efi", "vfat", EFI), part("msr", "", MSR), part("c", "ntfs", DATA),
                 part("rec", "ntfs", RECOVERY)),
            disk("data", part("msr2", "", MSR), part("daten", "ntfs", DATA)),
            disk("linux", part("esp", "vfat", EFI, ["/boot/efi"]), part("boot", "ext4", LINUX, ["/boot"]),
                 part("root", "btrfs", LINUX, ["/", "/home"])),
            disk("usb", part("stick", "vfat", EFI), tran="usb", rm=True),
        ]})
        found = {d.dev_path.rsplit("/", 1)[1]: d.system_partition for d in devices.parse_lsblk(text)}
        self.assertEqual(found, {"efi": True, "c": True, "rec": True, "daten": False,
                                 "root": False, "stick": False})
