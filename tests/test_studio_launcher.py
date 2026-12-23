import os
import subprocess
import unittest
from pathlib import Path


@unittest.skipUnless(os.name == "nt", "Windows PowerShell discovery")
class StudioDiscovery(unittest.TestCase):
    def test_windows_selection(self):
        subprocess.run(["powershell.exe","-NoProfile","-File",
                        str(Path(__file__).with_name("studio_discovery.ps1"))],check=True)
