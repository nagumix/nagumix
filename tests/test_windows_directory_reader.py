import ctypes
import os
from pathlib import Path
import stat
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

from src.file_navigator import FileNavigator
from src.settings_manager import SORT_METHODS
from src import windows_directory_reader as native
from tests.test_regression_10_unc_navigation import FakeScandir, SettingsStub


def signature_error(code=-2146893818):
    error = OSError("Synthetic enumeration failure")
    error.winerror = code
    return error


def entry(name, attributes=0, tag=0, size=1, modified=1):
    return native._DirectoryEntry(name, os.path.join("fixture", name),
                                  attributes, tag, modified, size)


class EntryMetadataTests(unittest.TestCase):
    def test_regular_and_non_symlink_reparse_entries_use_enumeration_metadata(self):
        for attributes, tag, expected in (
                (0, 0, True), (0x10, 0, False),
                (0x410, 0xA0000003, False),  # junction
                (0x400, 0x9000001A, True)):  # cloud reparse entry
            with self.subTest(attributes=attributes, tag=tag):
                value = entry("image.png", attributes, tag, 2**33 + 7, 123.5)
                with mock.patch.object(native.os, "stat", side_effect=AssertionError(
                        "ordinary metadata must not be re-queried")):
                    self.assertEqual(value.is_file(), expected)
                    self.assertEqual(value.stat().st_size, 2**33 + 7)
                    self.assertEqual(value.stat().st_mtime, 123.5)

    def test_symlink_follows_target_once_and_preserves_missing_and_error_semantics(self):
        for mode, expected in ((stat.S_IFREG, True), (stat.S_IFDIR, False)):
            value = entry("link.png", 0x400, 0xA000000C)
            metadata = SimpleNamespace(st_mode=mode, st_mtime=7, st_size=42)
            with mock.patch.object(native.os, "stat", return_value=metadata) as get:
                self.assertEqual(value.is_file(), expected)
                self.assertIs(value.stat(), metadata)
                get.assert_called_once_with(value.path)
        for error in (FileNotFoundError(), PermissionError()):
            value = entry("link.png", 0x400, 0xA000000C)
            with mock.patch.object(native.os, "stat", side_effect=error):
                if isinstance(error, FileNotFoundError):
                    self.assertFalse(value.is_file())
                else:
                    with self.assertRaises(PermissionError):
                        value.is_file()


@unittest.skipUnless(os.name == "nt", "Windows native enumeration")
class NativeEnumerationTests(unittest.TestCase):
    def api(self, names=(".", "..", "first.png", "second.png"), *,
            open_error=None, end_error=18, close_error=None):
        records = []
        for index, name in enumerate(names):
            data = native._FindData()
            data.name = name
            data.attributes = 0x10 if name in (".", "..") else 0
            data.size_high, data.size_low = 2, index
            ticks = (11_644_473_600 + index) * 10_000_000 + 1_250_000
            data.write.dwHighDateTime = ticks >> 32
            data.write.dwLowDateTime = ticks & 0xFFFFFFFF
            records.append(data)
        records = iter(records)

        def put(pointer):
            try:
                data = next(records)
            except StopIteration:
                ctypes.set_last_error(ctypes.c_int32(end_error).value)
                return False
            ctypes.memmove(pointer, ctypes.byref(data), ctypes.sizeof(data))
            return True

        def first(pattern, level, pointer, search, query, flags):
            self.assertEqual((pattern, level, search, query, flags),
                             (os.path.join("fixture", "*.*"), 1, 0, None, 2))
            if open_error is not None:
                ctypes.set_last_error(open_error)
                return ctypes.c_void_p(-1).value
            self.assertTrue(put(pointer))
            return 123

        def close(handle):
            self.assertEqual(handle, 123)
            if close_error is not None:
                ctypes.set_last_error(close_error)
                return False
            return True

        return SimpleNamespace(
            FindFirstFileExW=mock.Mock(side_effect=first),
            FindNextFileW=mock.Mock(side_effect=lambda handle, pointer: put(pointer)),
            FindClose=mock.Mock(side_effect=close))

    def test_complete_listing_copies_data_skips_dot_entries_and_closes_once(self):
        self.assertEqual(ctypes.sizeof(native._FindData), 592)
        api = self.api()
        with mock.patch.object(native, "_load_find_api", return_value=api):
            values = native.read_directory_entries_large_fetch("fixture")
        self.assertEqual([value.name for value in values], ["first.png", "second.png"])
        self.assertEqual([value.stat().st_size for value in values],
                         [2**33 + 2, 2**33 + 3])
        self.assertEqual([value.stat().st_mtime for value in values], [2.125, 3.125])
        api.FindClose.assert_called_once_with(123)

    def test_open_partial_and_close_failures_never_return_a_listing(self):
        for options, expected, closes in (
                ({"open_error": 5}, 5, 0),
                ({"open_error": 2}, 2, 0),
                ({"end_error": 0x80090006}, -2146893818, 1),
                ({"end_error": 5, "close_error": 6}, 5, 1),
                ({"close_error": 6}, 6, 1)):
            with self.subTest(options=options):
                api = self.api(**options)
                with mock.patch.object(native, "_load_find_api", return_value=api):
                    with self.assertRaises(OSError) as caught:
                        native.read_directory_entries_large_fetch("fixture")
                self.assertEqual(caught.exception.winerror, expected)
                self.assertEqual(api.FindClose.call_count, closes)

    def test_empty_exhaustion_and_copy_exception_close_handle(self):
        api = self.api(names=(".", ".."))
        with mock.patch.object(native, "_load_find_api", return_value=api):
            self.assertEqual(native.read_directory_entries_large_fetch("fixture"), [])
        api.FindClose.assert_called_once_with(123)
        api = self.api(names=("image.png",))
        with (mock.patch.object(native, "_load_find_api", return_value=api),
              mock.patch.object(native, "_DirectoryEntry", side_effect=RuntimeError())):
            with self.assertRaises(RuntimeError):
                native.read_directory_entries_large_fetch("fixture")
        api.FindClose.assert_called_once_with(123)

    def test_real_native_listing_matches_scandir_on_local_fixture(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index, name in enumerate(("image2.PNG", "été.png", "._image.png")):
                path = root / name
                path.write_bytes(b"x" * (index + 1))
                os.utime(path, (1_700_000_000 + index, 1_700_000_000 + index))
            (root / "folder.png").mkdir()
            with os.scandir(directory) as scan:
                expected = {value.name: value for value in scan}
            actual = native.read_directory_entries_large_fetch(directory)
            self.assertEqual({value.name for value in actual}, set(expected))
            for value in actual:
                other = expected[value.name]
                self.assertEqual(value.path, other.path)
                self.assertEqual(value.is_file(), other.is_file())
                self.assertEqual(value.stat().st_size, other.stat().st_size)
                self.assertEqual(value.stat().st_mtime, other.stat().st_mtime)


class NavigatorFallbackTests(unittest.TestCase):
    def setUp(self):
        self.navigator = FileNavigator(SettingsStub())
        self.addCleanup(self.close)
        self.current = os.path.join("fixture", "image2.png")
        patcher = mock.patch("src.file_navigator.os.path.exists", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def close(self):
        self.navigator.shutdown()
        self.assertTrue(self.navigator.wait_for_workers(2.0))

    def test_successful_scandir_does_not_use_native_fallback(self):
        with (mock.patch("src.file_navigator.os.scandir", return_value=FakeScandir([])),
              mock.patch("src.file_navigator.read_directory_entries_large_fetch") as fallback):
            result = self.navigator._read_directory(self.current)
        self.assertEqual(result.snapshot.files, ())
        fallback.assert_not_called()

    def test_fallback_requires_windows_and_exact_winerror(self):
        for platform, error in (("linux", signature_error()),
                                ("darwin", signature_error()),
                                ("win32", signature_error(5)),
                                ("win32", signature_error(0x80090007)),
                                ("win32", OSError(22, "Synthetic errno only"))):
            with self.subTest(platform=platform, code=getattr(error, "winerror", None)):
                with (mock.patch("src.file_navigator.sys.platform", platform),
                      mock.patch("src.file_navigator.os.scandir", side_effect=error),
                      mock.patch("src.file_navigator.read_directory_entries_large_fetch") as fallback):
                    result = self.navigator._read_directory(self.current)
                self.assertIsNone(result.snapshot)
                fallback.assert_not_called()
        for code in (-2146893818, 0x80090006):
            with (mock.patch("src.file_navigator.sys.platform", "win32"),
                  mock.patch("src.file_navigator.os.scandir", side_effect=signature_error(code)),
                  mock.patch("src.file_navigator.read_directory_entries_large_fetch",
                             return_value=[]) as fallback):
                self.assertEqual(self.navigator._read_directory(self.current).snapshot.files, ())
            fallback.assert_called_once_with("fixture")

    def test_partial_default_listing_is_replaced_and_all_sort_modes_match(self):
        values = [entry("image10.png", size=4, modified=3),
                  entry("image2.png", size=2, modified=2),
                  entry("été.PNG", size=1, modified=4),
                  entry("IMAGE2.PNG", size=2, modified=2),
                  entry("folder.png", attributes=0x10), entry("notes.txt"),
                  entry("._sidecar.png")]
        # Excluded names must be filtered before metadata access.
        for value in values[-2:]:
            value.is_file = mock.Mock(side_effect=AssertionError("excluded entry"))
            value.stat = mock.Mock(side_effect=AssertionError("excluded entry"))

        def interrupted():
            yield entry("partial-only.png")
            raise signature_error()

        for method in SORT_METHODS:
            with self.subTest(method=method):
                self.navigator.settings_manager.sort_method = method
                with mock.patch("src.file_navigator.os.scandir", return_value=FakeScandir(values)):
                    expected = self.navigator._read_directory(self.current).snapshot
                with (mock.patch("src.file_navigator.sys.platform", "win32"),
                      mock.patch("src.file_navigator.os.scandir", return_value=FakeScandir(interrupted())),
                      mock.patch("src.file_navigator.read_directory_entries_large_fetch",
                                 return_value=values) as fallback):
                    actual = self.navigator._read_directory(self.current).snapshot
                self.assertEqual(actual, expected)
                self.assertEqual(len(actual.files), 3 if os.name == "nt" else 4)
                fallback.assert_called_once_with("fixture")

    def test_fallback_failure_is_not_cached_and_explicit_retry_can_recover(self):
        with (mock.patch("src.file_navigator.sys.platform", "win32"),
              mock.patch("src.file_navigator.os.scandir", side_effect=signature_error()) as scan,
              mock.patch("src.file_navigator.read_directory_entries_large_fetch",
                         side_effect=(signature_error(5), [entry("image2.png")])) as fallback):
            failed = self.navigator.discover_directory(self.current)
            self.assertIsNone(failed.snapshot)
            self.assertEqual(failed.failure.error_code, 5)
            self.assertEqual(self.navigator._file_cache, {})
            self.assertEqual(fallback.call_count, 1)
            recovered = self.navigator.discover_directory(self.current)
            self.assertEqual(recovered.snapshot.files, (self.current,))
            self.assertIs(self.navigator.discover_directory(self.current).snapshot,
                          recovered.snapshot)
            self.assertEqual((scan.call_count, fallback.call_count), (2, 2))

    def test_sync_navigation_and_preloading_share_recovered_snapshot(self):
        self.navigator.settings_manager.preload_count = "1"
        values = [entry(f"image{index}.png") for index in range(1, 6)]
        with (mock.patch("src.file_navigator.sys.platform", "win32"),
              mock.patch("src.file_navigator.os.scandir", side_effect=signature_error()) as scan,
              mock.patch("src.file_navigator.read_directory_entries_large_fetch",
                         return_value=values) as fallback,
              mock.patch.object(self.navigator, "request_preloads", return_value=True) as preload):
            self.assertEqual(self.navigator.get_next_file(self.current),
                             (values[2].path, False))
            self.assertEqual(self.navigator.get_previous_file(self.current),
                             (values[0].path, False))
            self.assertTrue(self.navigator.start_preloading(self.current))
            self.assertEqual(self.navigator.get_files_in_directory(self.current),
                             ([value.path for value in values], 1))
            preload.assert_called_once_with([values[2].path, values[0].path])
            scan.assert_called_once_with("fixture")
            fallback.assert_called_once_with("fixture")

    def test_async_navigation_and_preloading_each_recover_from_a_cold_cache(self):
        self.navigator.settings_manager.preload_count = "1"
        values = [entry(f"image{index}.png") for index in range(1, 6)]
        caller_thread = threading.get_ident()
        for first_request in ("navigation", "preloading"):
            with self.subTest(first_request=first_request):
                self.navigator.clear_cache()
                delivered, worker_threads = [], []

                def recover(directory):
                    worker_threads.append(threading.get_ident())
                    return values

                with (mock.patch("src.file_navigator.sys.platform", "win32"),
                      mock.patch("src.file_navigator.os.scandir", side_effect=signature_error()) as scan,
                      mock.patch("src.file_navigator.read_directory_entries_large_fetch",
                                 side_effect=recover) as fallback,
                      mock.patch.object(self.navigator, "request_preloads", return_value=True) as preload):
                    requests = {
                        "navigation": lambda: self.navigator.request_navigation(
                            self.current, 1, "route-test", delivered.append),
                        "preloading": lambda: self.navigator.request_preloading(self.current),
                    }
                    self.assertTrue(requests[first_request]())
                    self.assertTrue(self.navigator.wait_for_workers(2.0))
                    other = "preloading" if first_request == "navigation" else "navigation"
                    self.assertTrue(requests[other]())
                    self.assertTrue(self.navigator.wait_for_workers(2.0))
                    self.assertEqual(len(delivered), 1)
                    self.assertIsNone(delivered[0].failure)
                    self.assertEqual(delivered[0].target_path, values[2].path)
                    # Discovery may list the folder; only the configured neighbours
                    # are submitted for image preloading.
                    preload.assert_called_once_with([values[2].path, values[0].path])
                    scan.assert_called_once_with("fixture")
                    fallback.assert_called_once_with("fixture")
                    self.assertEqual(len(worker_threads), 1)
                    self.assertNotEqual(worker_threads[0], caller_thread)

    def test_cache_invalidation_reads_new_neighbors_through_fallback(self):
        old = [entry("image1.png"), entry("image2.png")]
        fresh = old + [entry("image3.png")]
        with (mock.patch("src.file_navigator.sys.platform", "win32"),
              mock.patch("src.file_navigator.os.scandir", side_effect=signature_error()) as scan,
              mock.patch("src.file_navigator.read_directory_entries_large_fetch",
                         side_effect=(old, fresh)) as fallback):
            self.assertEqual(self.navigator.get_next_file(self.current),
                             (old[0].path, True))
            self.navigator.clear_cache()
            self.assertEqual(self.navigator.get_next_file(self.current),
                             (fresh[2].path, False))
            self.assertEqual((scan.call_count, fallback.call_count), (2, 2))

    def test_clear_and_shutdown_discard_delayed_fallback_results(self):
        for action in ("clear_cache", "shutdown"):
            entered, release = threading.Event(), threading.Event()
            delivered = []
            navigator = FileNavigator(SettingsStub())

            def fallback(directory):
                entered.set()
                if not release.wait(2.0):
                    raise TimeoutError("test did not release fallback")
                return [entry("image2.png"), entry("image3.png")]

            try:
                with (mock.patch("src.file_navigator.sys.platform", "win32"),
                      mock.patch("src.file_navigator.os.scandir", side_effect=signature_error()),
                      mock.patch("src.file_navigator.read_directory_entries_large_fetch", side_effect=fallback)):
                    navigator.request_navigation(self.current, 1, action, delivered.append)
                    self.assertTrue(entered.wait(1.0))
                    getattr(navigator, action)()
                    release.set()
                    self.assertTrue(navigator.wait_for_workers(2.0))
                    self.assertEqual(delivered, [])
                    self.assertEqual(navigator._file_cache, {})
            finally:
                release.set()
                navigator.shutdown()
                self.assertTrue(navigator.wait_for_workers(2.0))


if __name__ == "__main__":
    unittest.main()
