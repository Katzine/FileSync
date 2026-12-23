import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CSC = ROOT / 'tools/roslyn/csc.exe'
INTERNAL = ROOT / 'vendor-source/MediaDevices/MediaDevicesShare/Internal'
HARNESS = Path(__file__).with_name('TransferDirectoryTests.cs').resolve()


@unittest.skipUnless(os.name == 'nt', 'Requires Windows .NET Framework')
class TransferDirectoryTests(unittest.TestCase):
    def test_phone_directory_collision_checks(self):
        # Compile the actual reader and WPD constants against managed test doubles only.
        sources = [INTERNAL / name for name in (
            'TransferDirectory.cs', 'PropertyKey.cs', 'ObjectProperties.cs', 'WPD.cs',
        )]
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'TransferDirectoryTests.exe'
            for command in (
                [CSC, '/nologo', '/target:exe', '/define:NETFRAMEWORK', f'/out:{exe}', *sources, HARNESS],
                [exe],
            ):
                result = subprocess.run(
                    command, cwd=tmp, creationflags=subprocess.CREATE_NO_WINDOW,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30,
                )
                self.assertEqual(result.returncode, 0, result.stdout)


if __name__ == '__main__':
    unittest.main()
