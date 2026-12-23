import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CSC = ROOT / 'tools/roslyn/csc.exe'
WRAPPER = ROOT / 'vendor-source/MediaDevices/MediaDevicesShare/Internal/StreamWrapper.cs'
HARNESS = Path(__file__).with_name('StreamWrapperTests.cs').resolve()


@unittest.skipUnless(os.name == 'nt', 'Requires Windows .NET Framework')
class StreamWrapperTests(unittest.TestCase):
    def test_phone_stream_io(self):
        # Use the same .NET Framework compiler and unmodified source as build-mediadevices.ps1.
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'StreamWrapperTests.exe'
            for command in (
                [CSC, '/nologo', '/target:exe', '/define:NETFRAMEWORK', f'/out:{exe}', WRAPPER, HARNESS],
                [exe],
            ):
                result = subprocess.run(
                    command, cwd=tmp, creationflags=subprocess.CREATE_NO_WINDOW,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30,
                )
                self.assertEqual(result.returncode, 0, result.stdout)


if __name__ == '__main__':
    unittest.main()
