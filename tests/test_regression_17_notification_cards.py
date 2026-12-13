import unittest
from types import SimpleNamespace

import wx

from src.canvas_panel import (
    CanvasPanel,
    _busy_cards,
    _start_feedback,
    DropEntry,
    ImageObjectList,
    DropOperation,
    ExportOperation,
    SaveOperation,
    SceneLoadOperation,
)
from src.canvas_saving import CanvasSaveCancellation
from src.exporting import ExportCancellation
from src.image_object import ImageObject
from src.settings_manager import NOTIFICATION_DEFAULTS


class FakeClock:
    def __init__(self):
        self.value = 100.0

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class FakeTimer:
    def __init__(self):
        self.running = False
        self.starts = []

    def IsRunning(self):
        return self.running

    def Start(self, delay_ms, mode):
        self.running = True
        self.starts.append((delay_ms, mode))

    def Stop(self):
        self.running = False


class FakeDC:
    def GetTextExtent(self, text):
        return SimpleNamespace(width=max(20, len(text) * 7), height=14)

    def SetPen(self, *args):
        pass

    def SetBrush(self, *args):
        pass

    def SetTextForeground(self, *args):
        pass

    def DrawRoundedRectangle(self, *args):
        pass

    def DrawText(self, *args):
        pass


class Settings:
    def __init__(self):
        self.notifications = NOTIFICATION_DEFAULTS.copy()

    def get_notification_settings(self):
        return self.notifications

    def get_setting(self, section, key, fallback=None):
        return fallback


class CanvasHarness:
    _draw_drop_status = CanvasPanel._draw_drop_status
    _drop_status_lines = CanvasPanel._drop_status_lines
    _draw_scene_status = CanvasPanel._draw_scene_status
    _scene_status_lines = CanvasPanel._scene_status_lines
    _draw_export_status = CanvasPanel._draw_export_status
    _draw_save_status = CanvasPanel._draw_save_status
    _on_save_finished = CanvasPanel._on_save_finished
    last_notification_text = CanvasPanel.last_notification_text
    _finalize_drop_operation = CanvasPanel._finalize_drop_operation
    _commit_scene_operation = CanvasPanel._commit_scene_operation
    _on_export_finished = CanvasPanel._on_export_finished
    _schedule_overlay_clear = CanvasPanel._schedule_overlay_clear
    _reschedule_overlay_timer = CanvasPanel._reschedule_overlay_timer
    _stop_overlay_timer = CanvasPanel._stop_overlay_timer
    on_overlay_timer = CanvasPanel.on_overlay_timer
    cancel_export_operation = CanvasPanel.cancel_export_operation
    _handle_drop_card_click = CanvasPanel._handle_drop_card_click
    _handle_export_card_click = CanvasPanel._handle_export_card_click
    _point_in_rect = staticmethod(CanvasPanel._point_in_rect)
    _retire_drop_card = CanvasPanel._retire_drop_card
    _retire_scene_card = CanvasPanel._retire_scene_card
    _retire_export_card = CanvasPanel._retire_export_card

    def __init__(self, objects=()):
        self.image_objects = ImageObjectList(objects)
        self.selected_object = None
        self.marked_object = None
        self.settings_manager = Settings()
        self._last_notifications = {}
        self._monotonic = FakeClock()
        self._zoom_wheel_remainders = {}
        self.overlay_clear_timer = FakeTimer()
        self.drop_operation = None
        self.scene_operation = None
        self.export_operation = None
        self._drop_card_rect = None
        self._drop_cancel_rect = None
        self._scene_card_rect = None
        self._scene_cancel_rect = None
        self._export_card_rect = None
        self._export_cancel_rect = None
        self.refresh_count = 0
        self.file_navigator = SimpleNamespace(is_shutdown=False)

    def Refresh(self):
        self.refresh_count += 1

    def get_client_dimensions(self):
        return 500, 400

    def GetSize(self):
        return 500, 400

    def get_selected_object(self):
        return self.selected_object

    def start_preloading_for_object(self, obj):
        pass


def successful_drop(generation=1):
    obj = ImageObject("dropped.png")
    operation = DropOperation(generation, (20, 20), 0)
    operation.entries.append(
        DropEntry(1, "dropped.png", (20, 20), "succeeded", image_object=obj))
    return operation, obj


def successful_export(generation=1, **overrides):
    values = dict(
        generation=generation, destination="canvas.png", format_name="PNG",
        width=500, height=400, total=0,
        cancellation=ExportCancellation(), request_key=("export", generation),
    )
    values.update(overrides)
    return ExportOperation(**values)


class TestNotificationCardLifetimes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = wx.App.Get() or wx.App(False)

    def test_quiet_jobs_have_independent_delays_and_stale_ticks_are_harmless(self):
        canvas = CanvasHarness()
        clock = canvas._monotonic
        timer = canvas.overlay_clear_timer
        export = canvas.export_operation = successful_export(total=2)
        _start_feedback(canvas, export)
        self.assertEqual(timer.starts[-1][0], 300)
        canvas._draw_export_status(FakeDC())
        cancel = canvas._export_cancel_rect
        self.assertIsNotNone(cancel)
        clock.advance(0.2)
        scene = canvas.scene_operation = SceneLoadOperation(1, "test.json")
        _start_feedback(canvas, scene)
        canvas.on_overlay_timer(None)
        self.assertFalse(list(_busy_cards(canvas)))
        clock.advance(0.101)
        canvas.on_overlay_timer(None)
        self.assertEqual(list(_busy_cards(canvas)), [("export", export)])
        self.assertEqual(canvas._export_cancel_rect, cancel)
        CanvasPanel._on_export_progress(canvas, (1, SimpleNamespace(
            stage="rendering", rendered=1, visible=1, clipped=0, outside=0)))
        self.assertIn("1/2 rendered", CanvasPanel._export_status_lines(canvas, export))
        regions = []
        canvas.RefreshRect = lambda rect, **kwargs: regions.append(rect)
        clock.advance(0.101)
        canvas.on_overlay_timer(None)
        self.assertEqual(regions[0].height, 4)
        self.assertEqual(export.busy_frame, 1)
        clock.advance(0.1)
        canvas.on_overlay_timer(None)
        self.assertEqual(len(list(_busy_cards(canvas))), 2)
        replacement = canvas.scene_operation = SceneLoadOperation(2, "new.json")
        _start_feedback(canvas, replacement)
        self.assertTrue(canvas._handle_export_card_click(*cancel[:2]))
        clock.advance(0.11)
        canvas.on_overlay_timer(None)
        self.assertFalse(list(_busy_cards(canvas)))
        self.assertIsNone(replacement.busy_frame)
        canvas._overlay_shutdown = True
        canvas._reschedule_overlay_timer()
        self.assertFalse(timer.running)

    def test_fast_terminal_paint_keeps_deadline_during_other_activity(self):
        canvas = CanvasHarness()
        export = canvas.export_operation = successful_export()
        _start_feedback(canvas, export)
        canvas._monotonic.advance(0.1)
        export.terminal = export.committed = True
        export.stage = "success"
        canvas._draw_export_status(FakeDC())
        deadline = export.card_deadline
        self.assertAlmostEqual(deadline, 102.6)
        drop = canvas.drop_operation = DropOperation(1, (0, 0), 0)
        _start_feedback(canvas, drop)
        canvas._monotonic.advance(2.45)
        canvas.on_overlay_timer(None)
        self.assertEqual(list(_busy_cards(canvas)), [("drop", drop)])
        self.assertLessEqual(canvas.overlay_clear_timer.starts[-1][0], 51)
        canvas._draw_export_status(FakeDC())
        self.assertEqual(export.card_deadline, deadline)
        drop.terminal = True
        canvas._monotonic.advance(0.06)
        canvas.on_overlay_timer(None)
        self.assertIsNone(canvas.export_operation)
        self.assertFalse(canvas.overlay_clear_timer.running)

    def test_successful_drop_starts_on_first_paint_and_expires_due(self):
        canvas = CanvasHarness()
        operation, obj = successful_drop()
        obj._prepared_bitmap = object()
        canvas.drop_operation = operation

        self.assertTrue(canvas._finalize_drop_operation())
        self.assertIsNone(operation.card_deadline)
        canvas._draw_drop_status(FakeDC())
        self.assertAlmostEqual(operation.card_deadline, 102.5)
        bitmap = obj._prepared_bitmap

        canvas._monotonic.advance(2.499)
        canvas.on_overlay_timer(None)
        self.assertIs(canvas.drop_operation, operation)
        canvas._monotonic.advance(0.001)
        canvas.on_overlay_timer(None)
        self.assertIsNone(canvas.drop_operation)
        self.assertIsNone(canvas._drop_card_rect)
        self.assertIsNone(canvas._drop_cancel_rect)
        self.assertIs(obj._prepared_bitmap, bitmap)

    def test_empty_scene_completion_is_a_routine_success(self):
        canvas = CanvasHarness()
        operation = SceneLoadOperation(1, "empty.json", stage="decoding")
        canvas.scene_operation = operation

        self.assertTrue(canvas._commit_scene_operation(operation))
        canvas._draw_scene_status(FakeDC())
        self.assertAlmostEqual(operation.card_deadline, 102.5)
        canvas._monotonic.advance(2.5)
        canvas.on_overlay_timer(None)
        self.assertIsNone(canvas.scene_operation)
        self.assertIsNone(canvas._scene_card_rect)

    def test_background_only_export_completion_is_a_routine_success(self):
        canvas = CanvasHarness()
        operation = successful_export()
        canvas.export_operation = operation
        result = SimpleNamespace(
            destination="canvas.png", rendered=0, visible=0, clipped=0,
            outside=0, failures=(), error=None, committed=True, status="success")

        self.assertTrue(canvas._on_export_finished((1, result)))
        canvas._draw_export_status(FakeDC())
        self.assertAlmostEqual(operation.card_deadline, 102.5)
        canvas._monotonic.advance(2.5)
        canvas.on_overlay_timer(None)
        self.assertIsNone(canvas.export_operation)
        self.assertIsNone(canvas._export_card_rect)

    def test_multiple_cards_use_independent_presentation_deadlines(self):
        canvas = CanvasHarness()
        drop, _ = successful_drop()
        drop.terminal = True
        scene = SceneLoadOperation(1, "scene.json", stage="complete",
                                    committed=True, terminal=True)
        canvas.drop_operation = drop
        canvas.scene_operation = scene
        canvas._draw_drop_status(FakeDC())
        canvas._monotonic.advance(1.0)
        canvas._draw_scene_status(FakeDC())
        self.assertEqual((drop.card_deadline, scene.card_deadline), (102.5, 103.5))

        canvas._monotonic.advance(1.5)
        canvas.on_overlay_timer(None)
        self.assertIsNone(canvas.drop_operation)
        self.assertIs(canvas.scene_operation, scene)
        self.assertTrue(canvas.overlay_clear_timer.IsRunning())
        self.assertEqual(canvas.overlay_clear_timer.starts[-1][0], 1000)

    def test_repeated_paints_do_not_extend_deadline_and_delayed_paint_gets_full_interval(self):
        canvas = CanvasHarness()
        operation, _ = successful_drop()
        operation.terminal = True
        canvas.drop_operation = operation
        canvas._monotonic.advance(10.0)
        canvas._draw_drop_status(FakeDC())
        first_deadline = operation.card_deadline
        canvas._monotonic.advance(1.0)
        canvas._draw_drop_status(FakeDC())
        self.assertEqual(operation.card_deadline, first_deadline)
        self.assertEqual(first_deadline, 112.5)

    def test_failures_partial_success_canceled_and_clipping_warnings_persist(self):
        canvas = CanvasHarness()
        failed_drop, _ = successful_drop()
        failed_drop.entries[0].state = "failed"
        failed_drop.entries[0].image_object = None
        failed_drop.entries[0].error = "decode failed"
        failed_drop.terminal = True
        canvas.drop_operation = failed_drop
        canvas._draw_drop_status(FakeDC())
        self.assertIsNone(failed_drop.card_deadline)

        scene = SceneLoadOperation(1, "failed.json", stage="failed",
                                   terminal=True)
        canvas.scene_operation = scene
        canvas._draw_scene_status(FakeDC())
        self.assertIsNone(scene.card_deadline)

        export = successful_export(clipped=1, total=1, rendered=1,
                                   visible=1, committed=True, stage="success",
                                   terminal=True)
        canvas.export_operation = export
        canvas._draw_export_status(FakeDC())
        self.assertIsNone(export.card_deadline)

    def test_active_export_keeps_cancel_and_has_no_success_deadline(self):
        canvas = CanvasHarness()
        canvas.settings_manager.notifications.update(hide_warnings=True, warning_seconds=0.5)
        operation = successful_export(total=2, stage="rendering", rendered=1)
        canvas.export_operation = operation
        canvas._draw_export_status(FakeDC())
        canvas._monotonic.advance(60)
        canvas.on_overlay_timer(None)
        self.assertIs(canvas.export_operation, operation)
        self.assertIsNone(operation.card_deadline)
        self.assertIsNotNone(canvas._export_cancel_rect)
        self.assertTrue(canvas._handle_export_card_click(*canvas._export_cancel_rect[:2]))
        self.assertEqual(operation.stage, "canceled")
        canvas._draw_export_status(FakeDC())
        self.assertIsNone(operation.card_deadline)
        self.assertEqual(canvas.last_notification_text(), "")

    def test_timed_attention_retains_only_latest_per_kind_across_success(self):
        canvas = CanvasHarness()
        prefs = canvas.settings_manager.notifications
        drop, _ = successful_drop()
        drop.entries.append(DropEntry(2, "bad.png", (0, 0), "failed", "decode error"))
        drop.terminal = True
        canvas.drop_operation = drop
        canvas._draw_drop_status(FakeDC())
        prefs.update(hide_warnings=True, warning_seconds=4.0, success_seconds=0.5)
        canvas._draw_drop_status(FakeDC())
        self.assertIsNone(drop.card_deadline)
        self.assertTrue(canvas._handle_drop_card_click(*canvas._drop_card_rect[:2]))

        canvas.export_operation = successful_export(
            committed=True, stage="success", clipped=1, terminal=True)
        canvas._draw_export_status(FakeDC())
        prefs.update(warning_seconds=1.0)
        canvas._monotonic.advance(1)
        canvas._draw_export_status(FakeDC())
        self.assertEqual(canvas.export_operation.card_deadline, 104)
        canvas._monotonic.advance(3)
        canvas.on_overlay_timer(None)
        self.assertIsNone(canvas._export_card_rect)
        self.assertIsNone(canvas.export_operation)
        self.assertIn("1 clipped", canvas.last_notification_text())

        canvas.export_operation = successful_export(
            2, committed=True, stage="success", terminal=True)
        canvas._draw_export_status(FakeDC())
        canvas._monotonic.advance(0.5)
        canvas.on_overlay_timer(None)
        self.assertIsNone(canvas.export_operation)
        self.assertIn("1 clipped", canvas.last_notification_text())
        canvas.export_operation = successful_export(
            3, stage="failed", error="disk full", terminal=True)
        canvas._draw_export_status(FakeDC())
        text = canvas.last_notification_text()
        self.assertIn("disk full", text)
        self.assertNotIn("1 clipped", text)
        self.assertIn("bad.png: decode error", text)
        self.assertNotIn("Click to dismiss", text)

    def test_save_waits_for_warning_details_when_cancel_loses_commit_race(self):
        canvas = CanvasHarness()
        canvas.settings_manager.notifications.update(hide_warnings=True, warning_seconds=6)
        token = CanvasSaveCancellation()
        operation = SaveOperation(1, "scene.json", 1, token, ("save", 1), 0, 1, True)
        canvas.save_operation = operation
        canvas._draw_save_status(FakeDC())
        token.replace("unused", "unused", lambda *_: None)
        CanvasPanel.cancel_save_operation(canvas)
        canvas._draw_save_status(FakeDC())
        self.assertIsNone(operation.card_deadline)
        warning = SimpleNamespace(source_path="test.png", reason="unreadable")
        result = SimpleNamespace(destination="scene.json", completed=1, total=1,
                                 warnings=(warning,), error=None, status="success", committed=True)
        self.assertTrue(canvas._on_save_finished((1, result)))
        canvas._draw_save_status(FakeDC())
        self.assertEqual(operation.card_deadline, 106)
        canvas._monotonic.advance(6)
        canvas.on_overlay_timer(None)
        self.assertIsNone(canvas.save_operation)
        self.assertIsNone(canvas._save_card_rect)
        self.assertTrue(operation.committed)
        self.assertIn("test.png: unreadable", canvas.last_notification_text())

    def test_manual_dismissal_retires_card_and_hit_regions(self):
        canvas = CanvasHarness()
        operation, _ = successful_drop()
        operation.terminal = True
        canvas.drop_operation = operation
        canvas._draw_drop_status(FakeDC())
        left, top, _, _ = canvas._drop_card_rect
        self.assertTrue(canvas._handle_drop_card_click(left + 1, top + 1))
        self.assertIsNone(canvas.drop_operation)
        self.assertIsNone(canvas._drop_card_rect)
        self.assertIsNone(canvas._drop_cancel_rect)
        self.assertFalse(canvas.overlay_clear_timer.IsRunning())

    def test_replacing_card_makes_old_timer_delivery_harmless(self):
        canvas = CanvasHarness()
        old, _ = successful_drop(1)
        old.terminal = True
        canvas.drop_operation = old
        canvas._draw_drop_status(FakeDC())
        self.assertEqual(old.card_deadline, 102.5)
        canvas._retire_drop_card()
        canvas._monotonic.advance(1.0)
        new, _ = successful_drop(2)
        new.terminal = True
        canvas.drop_operation = new
        canvas._draw_drop_status(FakeDC())
        canvas._monotonic.advance(1.5)
        canvas.on_overlay_timer(None)
        self.assertIs(canvas.drop_operation, new)

    def test_object_status_and_card_expire_independently(self):
        obj = ImageObject("peer.png")
        canvas = CanvasHarness([obj])
        obj.set_status_overlay("peer")
        canvas._schedule_overlay_clear(5000, obj)
        operation, _ = successful_drop()
        operation.terminal = True
        canvas.drop_operation = operation
        canvas._draw_drop_status(FakeDC())
        canvas._monotonic.advance(2.5)
        canvas.on_overlay_timer(None)
        self.assertIsNone(canvas.drop_operation)
        self.assertTrue(obj.show_status_overlay)
        self.assertEqual(canvas.overlay_clear_timer.starts[-1][0], 2500)

    def test_cancel_keeps_summary_persistent_and_removes_cancel_target(self):
        canvas = CanvasHarness()
        operation = successful_export(total=1, stage="rendering")
        canvas.export_operation = operation
        canvas._draw_export_status(FakeDC())
        left, top, _, _ = canvas._export_cancel_rect
        self.assertTrue(canvas.cancel_export_operation())
        self.assertEqual(operation.stage, "canceled")
        self.assertIsNone(operation.card_deadline)
        canvas._draw_export_status(FakeDC())
        self.assertIsNone(canvas._export_cancel_rect)
        self.assertTrue(canvas._handle_export_card_click(left + 1, top + 1)
                        if canvas._export_card_rect else False)


if __name__ == "__main__":
    unittest.main()
