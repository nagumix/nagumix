"""Focused numeric, pixel, persistence and asynchronous arrangement acceptance."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

import wx
from PIL import Image

from src.arrangement_planner import (
    LayoutInput, LayoutResult, LayoutTask, Placement, WorkBudget,
    choose_enlargement, plan_layout, validate_layout,
)
from src.canvas_panel import CanvasPanel, ImageObjectList
from src.canvas_state import CanvasStateError, validate_state, write_state, read_state
from src.exporting import ExportCancellation, render_export_snapshot
from src.file_navigator import FileNavigator
from src.image_geometry import CropReference, project_crop, capture_crop, scaled_size
from src.image_object import ImageObject
from src.image_pixels import load_source_pixels, load_animation_frame
from src.main_frame import MainFrame
from src.settings_dialog import SettingsDialog
from src.settings_manager import SettingsManager
from src.viewport_geometry import from_object, apply_to_object, reposition_content
from tests.test_regression_38_viewport import Harness


MIXED = [(2400, 1200), (1600, 1600), (1200, 2400), (2400, 1200)]
OUTLIERS = [(3600, 600), (1600, 1600), (600, 3600), (2400, 1200)]


def request(sizes, mode="visibility", bounds=(960, 600), gap=12, margin=20):
    return LayoutInput(tuple(CropReference(tuple(s), (0, 0, *s)) for s in sizes),
                       bounds, gap, margin, mode)


def transform(obj):
    return (obj.x, obj.y, obj.width, obj.height, obj.zoom_factor, obj.viewport_offset)


def pixels_object(size=(180, 120), crop=(23, 17, 110, 70)):
    obj = ImageObject("synthetic.png")
    pixels = Image.new("RGB", size)
    pixels.putdata([(x % 256, y % 256, (x + y) % 256)
                    for y in range(size[1]) for x in range(size[0])])
    obj._original_image = pixels
    obj.viewport_offset = crop[:2]
    obj.width, obj.height = crop[2:]
    return obj


class ManualNavigator:
    is_shutdown = False

    def __init__(self):
        self.calls = []

    def request_arrangement(self, task, key, callback):
        self.calls.append((task, key, callback))
        return True

    def cancel_arrangement_work(self, key):
        return True


class Canvas(Harness):
    get_client_dimensions = CanvasPanel.get_client_dimensions
    begin_arrangement = CanvasPanel.begin_arrangement

    def __init__(self, objects):
        super().__init__(objects)
        self.file_navigator = ManualNavigator()
        self.settings = {"spacing": 8, "outer_margin": 10}
        self.settings_manager = SimpleNamespace(
            get_arrangement_settings=lambda: dict(self.settings))

    def finish(self):
        task, _, callback = self.file_navigator.calls[-1]
        result = task.run()
        callback(result)
        return result


class TestNumericPlanning(unittest.TestCase):
    def test_fractional_native_rounding_uses_the_same_projection(self):
        # 100 * .58 is represented just below 58: source and crop must agree.
        for zoom in (.58, .29, 1.16):
            frame = scaled_size((100, 200), zoom)
            reference = capture_crop((100, 200), zoom, frame, (0, 0))
            self.assertEqual(project_crop(reference, zoom), (*frame, (0, 0)))
            cropped = capture_crop((100, 200), zoom, (17, 23), (3, 5))
            self.assertEqual(project_crop(cropped, zoom), (17, 23, (3, 5)))

    def test_mixed_outliers_and_12_25_with_timing_and_repeats(self):
        for sizes in (MIXED, OUTLIERS, MIXED + OUTLIERS + MIXED,
                      (MIXED + OUTLIERS) * 3 + [(1600, 1600)]):
            results = {}
            for mode in ("visibility", "fill"):
                with self.subTest(count=len(sizes), mode=mode):
                    inputs = request(sizes, mode)
                    start = time.perf_counter()
                    result = plan_layout(inputs)
                    elapsed = time.perf_counter() - start
                    self.assertEqual(result.status, "success")
                    validate_layout(inputs, result.placements)
                    self.assertLessEqual(result.attempts, 100_000)
                    self.assertLessEqual(result.comparisons, 10_000_000)
                    self.assertEqual(result, plan_layout(inputs))
                    for region, p in zip(inputs.regions, result.placements):
                        self.assertLess(abs(p.width - region.box[2] * p.zoom), 1)
                        self.assertLess(abs(p.height - region.box[3] * p.zoom), 1)
                        self.assertLessEqual(p.zoom, 1)
                    results[mode] = sum(p.area for p in result.placements)
                    if len(sizes) in (12, 25):
                        print(f"numeric {len(sizes)} {mode}: {elapsed:.3f}s, "
                              f"{result.attempts} placements, {result.comparisons} comparisons")
            self.assertGreaterEqual(results["fill"], results["visibility"])

    def test_enlargement_gate_and_native_minimum(self):
        for mode in ("visibility", "fill"):
            inputs = request([(360, 180), (240, 240), (180, 360), (360, 180)], mode)
            result = plan_layout(inputs)
            self.assertEqual(result.status, "success")
            self.assertTrue(any(p.zoom > 1 for p in result.placements))
            self.assertLessEqual(max(p.zoom for p in result.placements), 2)
        base = (Placement(0, 0, 0, 40, 10, 1, (0, 0)),)
        exact = (replace(base[0], width=50),)
        self.assertIs(choose_enlargement(base, exact, (100, 10)), exact)
        self.assertIs(choose_enlargement(base, (replace(base[0], width=49),), (100, 10)), base)
        self.assertIsNone(choose_enlargement(None, exact, (100, 10)))
        self.assertIs(choose_enlargement(base, None, (100, 10)), base)
        tiny = request([(9, 5)], bounds=(1000, 1000))
        result = plan_layout(tiny)
        self.assertEqual(result.placements[0].zoom, 1)
        self.assertEqual((result.placements[0].width, result.placements[0].height), (9, 5))

    def test_invalid_minimum_exhaustion_cancel_and_no_count_cap(self):
        self.assertEqual(plan_layout(request([(1000000, 1)] * 2)).status, "unavailable")
        self.assertEqual(plan_layout(request([(10, 10)], gap=-1)).status, "invalid")
        self.assertEqual(plan_layout(request([(0, 10)])).status, "invalid")
        inputs = request(MIXED)
        result = plan_layout(inputs, WorkBudget(placements=0))
        self.assertEqual(result.status, "unavailable")
        self.assertTrue(result.exhausted)
        result = plan_layout(inputs, WorkBudget(placements=8))
        self.assertEqual(result.status, "success")
        self.assertTrue(result.exhausted)
        validate_layout(inputs, result.placements)
        self.assertEqual(plan_layout(inputs, WorkBudget(comparisons=0)).status, "unavailable")
        task = LayoutTask(inputs)
        task.cancel()
        self.assertEqual(task.run().status, "canceled")
        self.assertEqual(plan_layout(request([(64, 64)] * 26)).status, "success")


class TestCropAndController(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = wx.App.Get() or wx.App(False)

    def objects(self):
        objects = [pixels_object(), pixels_object((120, 180), (17, 23, 70, 110)),
                   pixels_object((300, 60), (11, 13, 270, 32)),
                   pixels_object((9, 5), (0, 0, 9, 5))]
        for obj in objects:
            self.addCleanup(obj.dispose_source_pixels)
        return objects

    def test_arrange_reads_current_settings_for_each_request(self):
        objects = [pixels_object((100, 100), (0, 0, 100, 100)) for _ in range(2)]
        for obj in objects:
            self.addCleanup(obj.dispose_source_pixels)
        canvas = Canvas(objects)
        with tempfile.TemporaryDirectory() as directory, mock.patch(
                "src.settings_manager.settings_path", return_value=Path(directory) / "settings.ini"):
            settings = canvas.settings_manager = SettingsManager()
            for mode in ("visibility", "fill"):
                for gap, margin in ((0, 0), (10, 7)):
                    settings.save_dialog_draft(dict(settings.get_dialog_draft(),
                                                   spacing=gap, margin=margin))
                    size = (200 + gap + 2 * margin, 100 + 2 * margin)
                    with mock.patch.object(canvas, "get_client_dimensions", return_value=size):
                        canvas.begin_arrangement(mode)
                        self.assertEqual(canvas.finish().status, "success")
                    self.assertEqual(sorted(transform(o)[:4] for o in objects), [
                        (margin, margin, 100, 100), (margin + 100 + gap, margin, 100, 100)])

    def test_repeats_mode_switch_add_save_reopen_duplicate_and_pixels(self):
        objects = self.objects()
        canvas = Canvas(objects)
        ids = [o.object_id for o in objects]
        references = [o.arrangement_crop() for o in objects]
        for mode in ("visibility", "visibility", "fill", "visibility"):
            canvas.begin_arrangement(mode)
            self.assertEqual(canvas.finish().status, "success")
            current = [transform(o) for o in objects]
            self.assertEqual([o.object_id for o in canvas.image_objects], ids)
            self.assertEqual([o.crop_reference for o in objects], references)
            if mode == "visibility":
                if "first" in locals():
                    self.assertEqual(current, first)
                first = current
            for obj, ref in zip(objects, references):
                for actual, raw in zip((*obj.viewport_offset, obj.width, obj.height), ref.box):
                    self.assertLess(abs(actual - raw * obj.zoom_factor), 1)
                rendered = obj._render_pil_crop()
                scaled = obj._original_image.resize(
                    (max(1, int(obj._original_image.width * obj.zoom_factor)),
                     max(1, int(obj._original_image.height * obj.zoom_factor))), Image.Resampling.LANCZOS)
                vx, vy = obj.viewport_offset
                expected = scaled.crop((vx, vy, vx + obj.width, vy + obj.height))
                self.assertEqual(rendered.tobytes(), expected.tobytes())
                rendered.close(); scaled.close(); expected.close()
        snapshot = CanvasPanel._capture_duplication_snapshot(canvas, objects[0])
        duplicate = ImageObject("duplicate")
        self.addCleanup(duplicate.dispose_source_pixels)
        try:
            duplicate.commit_duplicate_candidate(snapshot.pixels.copy(), snapshot)
            self.assertEqual(duplicate.crop_reference, references[0])
        finally:
            snapshot.release()
        CanvasPanel.add_image_object(canvas, duplicate)
        self.assertEqual([transform(o) for o in objects], first)  # No automatic reflow.
        canvas.begin_arrangement("fill"); canvas.finish()
        save = CanvasPanel._capture_canvas_save_snapshot(canvas, False)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scene.json"
            write_state(path, [o.record() for o in save.objects])
            loaded = read_state(path)
        clones = []
        for obj, record in zip(canvas.image_objects, loaded):
            clone = ImageObject(record["source_path"])
            clone.commit_scene_candidate(obj._original_image.copy(), record)
            self.addCleanup(clone.dispose_source_pixels)
            clones.append(clone)
        reopened = Canvas(clones)
        reopened.begin_arrangement("fill"); reopened.finish()
        self.assertEqual([transform(o) for o in clones], [transform(o) for o in canvas.image_objects])
        export = CanvasPanel._capture_export_snapshot(canvas)
        composite, result = render_export_snapshot(export, ExportCancellation())
        try:
            self.assertFalse(result.failures)
            for obj in canvas.image_objects:
                crop = obj._render_pil_crop()
                self.assertEqual(composite.getpixel((obj.x, obj.y))[:3], crop.getpixel((0, 0))[:3])
                crop.close()
        finally:
            composite.close(); export.release()

    def test_legacy_malformed_inconsistent_and_changed_source(self):
        obj = self.objects()[0]
        canvas = Canvas([obj]); canvas.begin_arrangement("fill"); canvas.finish()
        record = CanvasPanel._capture_canvas_save_snapshot(canvas, False).objects[0].record()
        legacy = dict(record); legacy.pop("crop_reference")
        self.assertNotIn("crop_reference", validate_state([legacy])[0])
        for bad in (None, {}, {"source_size": [180, 120], "box": [0, 0, float("nan"), 10]},
                    {"source_size": [180, 120], "box": [0, 0, 181, 10]},
                    {"source_size": [180, 120], "box": [0, 0, 5, 5]}):
            with self.assertRaises(CanvasStateError):
                validate_state([{**record, "crop_reference": bad}])
        wrong = Image.new("RGB", (90, 60))
        try:
            with self.assertRaises(ValueError):
                obj.commit_scene_candidate(wrong, record)
        finally:
            wrong.close()
        old = obj.crop_reference
        obj.x += 1
        self.assertEqual(obj.crop_reference, old)
        apply_to_object(obj, reposition_content(from_object(obj), (-3, 0)))
        self.assertIsNone(obj.crop_reference)
        obj._crop_reference = obj.arrangement_crop()
        obj.zoom_in()
        self.assertIsNone(obj.crop_reference)
        obj._crop_reference = obj.arrangement_crop()
        obj._original_image = Image.new("RGB", (180, 120))
        self.assertIsNone(obj.crop_reference)

    def test_stale_cancel_failure_and_unavailable_pixels_are_atomic(self):
        for change in (lambda c, o: setattr(o, "x", o.x + 1),
                       lambda c, o: setattr(c, "_size", (600, 400)),
                       lambda c, o: c.settings.update(spacing=9),
                       lambda c, o: setattr(o, "_source_revision", o._source_revision + 1),
                       lambda c, o: CanvasPanel.prepare_canvas_edit(c),
                       lambda c, o: CanvasPanel.cancel_arrangement(c)):
            obj = self.objects()[0]; canvas = Canvas([obj])
            canvas.begin_arrangement("fill")
            change(canvas, obj)
            expected = transform(obj)
            canvas.finish()
            self.assertEqual(transform(obj), expected)
        canvas = Canvas(self.objects())
        before = [transform(o) for o in canvas.image_objects]
        canvas.settings["spacing"] = 1000
        canvas.begin_arrangement("visibility")
        with mock.patch("src.canvas_panel.wx.MessageBox") as message:
            self.assertEqual(canvas.finish().status, "unavailable")
        message.assert_called_once()
        self.assertEqual([transform(o) for o in canvas.image_objects], before)
        missing = ImageObject("unreadable.png")
        with mock.patch.object(missing, "load_image", side_effect=AssertionError("I/O")):
            with self.assertRaises(ValueError):
                Canvas([missing]).begin_arrangement("visibility")

    def test_newer_request_old_snapshots_and_pending_navigation(self):
        obj = self.objects()[0]; canvas = Canvas([obj])
        before = transform(obj)
        save = CanvasPanel._capture_canvas_save_snapshot(canvas, False)
        export = CanvasPanel._capture_export_snapshot(canvas)
        old_generation = obj._work_generation
        canvas.begin_arrangement("visibility")
        old_task, _, old_callback = canvas.file_navigator.calls[-1]
        old_result = old_task.run()
        canvas.begin_arrangement("fill")
        old_callback(old_result)
        self.assertEqual(transform(obj), before)
        canvas.finish()
        self.assertGreater(obj._work_generation, old_generation)
        self.assertEqual((save.objects[0].width, save.objects[0].viewport_offset), (before[2], before[5]))
        composite, result = render_export_snapshot(export, ExportCancellation())
        try:
            self.assertFalse(result.failures)
            self.assertEqual(composite.getpixel((0, 0))[:3], (23, 17, 40))
        finally:
            composite.close(); export.release()

    def test_gif_frame_preserves_reference_and_old_intent_is_retired(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.gif"
            red, blue = Image.new("RGB", (180, 120), "red"), Image.new("RGB", (180, 120), "blue")
            red.save(path, save_all=True, append_images=[blue], duration=100, loop=0)
            red.close(); blue.close()
            obj = ImageObject(str(path))
            obj._original_image = load_source_pixels(path)
            self.addCleanup(obj.dispose_source_pixels)
            obj.width, obj.height, obj.viewport_offset = 110, 70, (23, 17)
            obj.set_animation_intent(1)
            old_generation = obj.animation.request_generation
            identity = obj.animation.source_identity
            canvas = Canvas([obj])
            CanvasPanel.show_animation_controls(canvas, obj.object_id)
            CanvasPanel._activate_animation_control(canvas, "pin")
            canvas.begin_arrangement("visibility")
            canvas.finish()
            self.assertTrue(canvas._animation_controls.pinned)
            self.assertEqual(CanvasPanel._animation_control_layout(canvas).object_id,
                             obj.object_id)
            reference = obj.crop_reference
            pixels = load_animation_frame(path, 1, expected_source_identity=identity)
            try:
                with self.assertRaises(ValueError):
                    obj.commit_animation_candidate(pixels, 1, identity, old_generation)
            finally:
                pixels.close()
            obj.set_animation_intent(1)
            obj.commit_animation_candidate(load_animation_frame(path, 1, expected_source_identity=identity),
                                           1, identity, obj.animation.request_generation)
            self.assertEqual(obj.crop_reference, reference)

    def test_sort_and_settings_reset_with_arrangement_completion_pending(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch(
                "src.settings_manager.settings_path", return_value=Path(directory) / "settings.ini"):
            settings = SettingsManager()
            frame = MainFrame(None, "test", settings, debug_mode=True)
            self.addCleanup(frame.Destroy)
            canvas = frame.canvas_panel
            self.addCleanup(canvas.shutdown_preloading)
            frame.SetClientSize((640, 480))
            frame.Layout()
            obj = self.objects()[0]
            # Start away from the zero-margin destination so delivery is observable.
            obj.x, obj.y = 24, 16
            canvas.image_objects = ImageObjectList([obj])
            original = transform(obj)
            crop = obj.arrangement_crop()

            def pending_completion(mode):
                with mock.patch.object(canvas.file_navigator, "request_arrangement",
                                       return_value=True) as submit:
                    canvas.begin_arrangement(mode)
                task, _, callback = submit.call_args.args
                result = task.run()
                self.assertEqual(result.status, "success")
                return lambda: callback(result)

            def reset_dialog(dialog):
                dialog.on_reset(None)
                self.assertEqual(dialog.snapshot()["sort"], "natural_asc")
                with mock.patch.object(dialog, "IsModal", return_value=True), \
                        mock.patch.object(dialog, "EndModal") as end:
                    if save:
                        dialog.on_ok(None)
                    else:
                        dialog.on_cancel()
                return end.call_args.args[0]

            finish = pending_completion("visibility")
            frame._choose_cycling_order("name_desc")
            finish()
            self.assertEqual(transform(obj), original)
            for save in (False, True):
                finish = pending_completion("fill")
                with mock.patch.object(SettingsDialog, "ShowModal", reset_dialog):
                    frame.on_open_settings(None)
                before_delivery = transform(obj)
                finish()
                expected_sort = "natural_asc" if save else "name_desc"
                self.assertEqual(SettingsManager().get_sort_method(), expected_sort)
                def check_menu(menu):
                    cycling = menu.FindItemById(menu.FindItem("Cycling order")).GetSubMenu()
                    checked = [item.GetItemLabelText() for item in cycling.GetMenuItems()
                               if item.IsChecked()]
                    self.assertEqual(checked, ["Natural Order (ascending)" if save
                                               else "Alphabetical (Z-A)"])
                with mock.patch.object(frame, "PopupMenu", side_effect=check_menu):
                    frame.on_right_click(None)
                if save:
                    self.assertEqual(transform(obj), before_delivery)
                else:
                    self.assertNotEqual(transform(obj), before_delivery)
                    self.assertEqual(obj.crop_reference, crop)
                    # A late second result must not put the object back here.
                    obj.x += 5

            finish = pending_completion("visibility")
            finish()
            scene = Path(directory) / "scene.json"
            record = canvas._capture_canvas_save_snapshot(False).objects[0].record()
            write_state(scene, [record])
            reopened = ImageObject(obj.source_path)
            self.addCleanup(reopened.dispose_source_pixels)
            reopened.commit_scene_candidate(obj._original_image.copy(), read_state(scene)[0])
            self.assertEqual((transform(reopened), reopened.crop_reference), (transform(obj), crop))
            export = canvas._capture_export_snapshot()
            self.addCleanup(export.release)
            composite, result = render_export_snapshot(export, ExportCancellation())
            self.addCleanup(composite.close)
            self.assertFalse(result.failures)
            with reopened._render_pil_crop() as pixels:
                self.assertEqual(composite.getpixel((obj.x, obj.y))[:3], pixels.getpixel((0, 0))[:3])

    def test_menu_commands_both_contexts_and_confirmation_cancel(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch(
                "src.settings_manager.settings_path", return_value=Path(directory) / "settings.ini"):
            frame = MainFrame(None, "test", SettingsManager(), debug_mode=True)
            self.addCleanup(frame.Destroy)
            self.addCleanup(frame.canvas_panel.shutdown_preloading)
            obj = self.objects()[0]
            frame.canvas_panel.image_objects = ImageObjectList([obj])
            for context in (None, obj.object_id):
                frame.canvas_panel._context_object_id = context
                labels = []
                def popup(menu):
                    labels.extend(item.GetItemLabelText() for item in menu.GetMenuItems())
                    for label, mode in (("Arrange All (Prioritize Visibility)", "visibility"),
                                        ("Arrange All (Prioritize Fill)", "fill")):
                        event = wx.CommandEvent(wx.EVT_MENU.typeId, menu.FindItem(label))
                        frame.GetEventHandler().ProcessEvent(event)
                with mock.patch.object(frame, "PopupMenu", side_effect=popup), \
                        mock.patch("src.main_frame.wx.MessageBox", return_value=wx.YES), \
                        mock.patch.object(frame.canvas_panel, "begin_arrangement") as begin:
                    frame.on_right_click(SimpleNamespace())
                self.assertEqual(begin.call_args_list, [mock.call("visibility"), mock.call("fill")])
                self.assertIn("Arrange All (No Resize)", labels)
                self.assertIn("Cycling order", labels)
                self.assertIn("Last notification…", labels)
                self.assertNotIn("Arrange All (With Resize)", labels)
                self.assertLess(labels.index("Arrange All (Prioritize Visibility)"),
                                labels.index("Arrange All (Prioritize Fill)"))
            with mock.patch("src.main_frame.wx.MessageBox", return_value=wx.NO), \
                    mock.patch.object(frame.canvas_panel, "begin_arrangement") as begin:
                frame.on_arrange_visibility(None)
            begin.assert_not_called()


class TestBoundedWorker(unittest.TestCase):
    def test_real_worker_dispatch_numeric_only_and_shutdown(self):
        callbacks = []
        done = threading.Event()
        def dispatch(callback, result):
            callbacks.append((callback, result, threading.get_ident()))
            done.set()
        navigator = FileNavigator(SimpleNamespace(get_setting=lambda *args: args[-1]), result_dispatch=dispatch)
        self.addCleanup(navigator.shutdown)
        inputs = request(MIXED)
        task = LayoutTask(inputs)
        self.assertTrue(navigator.request_arrangement(task, ("arrangement", 1), lambda r: r))
        self.assertTrue(done.wait(5))
        callback, result, worker_id = callbacks[0]
        self.assertNotEqual(worker_id, threading.get_ident())
        self.assertEqual(callback(result).status, "success")
        navigator.shutdown()
        self.assertFalse(navigator.request_arrangement(LayoutTask(inputs), ("arrangement", 2), lambda r: r))
