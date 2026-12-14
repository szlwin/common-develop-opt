"""Run the regular path suite and a privilege-only symlink check as a Windows user."""
import ctypes
from ctypes import wintypes
from pathlib import Path
import sys
import tempfile
import unittest

from symlinks import symlink_or_skip


class PrivilegedLink(type(Path())):
    def symlink_to(self, target, target_is_directory=False):
        # Unlike os.symlink, do not request the optional Developer Mode
        # exemption. Windows decides whether this account has the privilege.
        create = ctypes.WinDLL("kernel32", use_last_error=True).CreateSymbolicLinkW
        create.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
        create.restype = ctypes.c_ubyte
        if not create(str(self), str(target), int(target_is_directory)):
            raise ctypes.WinError(ctypes.get_last_error())


class PrivilegeTest(unittest.TestCase):
    def test_link_requiring_account_privilege(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target"
            target.touch()
            link = PrivilegedLink(directory) / "link"
            symlink_or_skip(link, target)
            self.assertTrue(link.is_symlink())


if __name__ == "__main__":
    # Start-Process inherits the runner's USERNAME. Query the process token.
    name = ctypes.create_unicode_buffer(257)
    length = wintypes.DWORD(len(name))
    if not ctypes.WinDLL("advapi32", use_last_error=True).GetUserNameW(name, ctypes.byref(length)):
        raise ctypes.WinError(ctypes.get_last_error())
    print("Windows user", name.value, file=sys.stderr)
    if name.value.casefold() != "wklimited":
        sys.exit("Unexpected Windows account")
    suite = unittest.defaultTestLoader.discover(str(Path(__file__).resolve().parents[1]), "test_resource_paths.py")
    suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(PrivilegeTest))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not any(isinstance(test, PrivilegeTest) and "WinError 1314" in reason for test, reason in result.skipped):
        sys.exit("Expected a standard user without SeCreateSymbolicLinkPrivilege")
    sys.exit(not result.wasSuccessful())
