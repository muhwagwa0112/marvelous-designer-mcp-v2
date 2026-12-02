"""Registration must not require or create generated-batch approval authority."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from marvd_mcp.generated_acquisition import InstalledGeneratedAcquisitionSource


class GeneratedAcquisitionRegistrationTests(unittest.TestCase):
    def test_registration_precedes_approval_without_creating_authority(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            bridge = SimpleNamespace(root=root / "native", authority_root=root / "broker")

            source = InstalledGeneratedAcquisitionSource(bridge, SimpleNamespace())

            self.assertFalse(bridge.root.exists())
            self.assertFalse(bridge.authority_root.exists())
            with self.assertRaises(FileNotFoundError) as missing:
                _ = source.store
            self.assertEqual(Path(missing.exception.filename), bridge.root / "secret.bin")
            self.assertFalse((bridge.root / "secret.bin").exists())


if __name__ == "__main__":
    unittest.main()
