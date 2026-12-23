import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CSC = ROOT / 'tools/roslyn/csc.exe'
LOOKUP = ROOT / 'vendor-source/MediaDevices/MediaDevicesShare/Internal/TransferLookup.cs'
HARNESS = Path(__file__).with_name('TransferLookupTests.cs').resolve()


@unittest.skipUnless(os.name == 'nt', 'Requires Windows .NET Framework')
class TransferLookupTests(unittest.TestCase):
    def test_phone_path_and_rollback_lookup(self):
        # Compile only the production lookup and the managed in-memory phone.
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'TransferLookupTests.exe'
            for command in (
                [CSC, '/nologo', '/target:exe', '/define:NETFRAMEWORK', f'/out:{exe}', LOOKUP, HARNESS],
                [exe],
            ):
                result = subprocess.run(
                    command, cwd=tmp, creationflags=subprocess.CREATE_NO_WINDOW,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30,
                )
                self.assertEqual(result.returncode, 0, result.stdout)


if __name__ == '__main__':
    unittest.main()
