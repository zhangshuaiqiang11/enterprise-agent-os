import tempfile
import unittest
from pathlib import Path

from packages.storage.object_store import FilesystemObjectStore


class FilesystemObjectStoreTests(unittest.TestCase):
    def test_round_trip_and_safe_key_mapping(self):
        with tempfile.TemporaryDirectory() as directory:
            store = FilesystemObjectStore(Path(directory), "test-bucket")
            key = "tenants/acme/files/id/../../outside.txt"
            saved = store.put_bytes(key, b"offline bytes", "text/plain")

            self.assertEqual(saved.size_bytes, 13)
            self.assertEqual(store.read_bytes(key), b"offline bytes")
            self.assertEqual(list(store.iter_bytes(key, 4)), [b"offl", b"ine ", b"byte", b"s"])
            self.assertEqual(len(list(Path(directory).iterdir())), 1)
            store.delete(key)
            self.assertEqual(list(Path(directory).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
