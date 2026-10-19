"""Focused command routing and native wx focus boundaries for canvas removal."""
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import wx
from PIL import Image

from src import canvas_bindings as bindings
from src.image_object import ImageObject
from src.main_frame import MainFrame
from tests.test_regression_14_async_drops import SettingsStub
from tests import test_regression_60_onboarding as onboarding


class DeleteSelectedObjectTests(unittest.TestCase):
    key = staticmethod(onboarding.OnboardingTests.key)

    @classmethod
    def setUpClass(cls):
        cls.app = wx.App.Get() or wx.App(False)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "source.png"
        Image.new("RGB", (8, 8), "red").save(self.path)
        self.source_bytes = self.path.read_bytes()
        self.frame = MainFrame(None, "Canvas removal", SettingsStub(), debug_mode=True)
        self.canvas = self.frame.canvas_panel
        self.frame.Show()
        self.canvas.SetFocus()
        wx.Yield()
        self.first = ImageObject(str(self.path))
        self.second = ImageObject(str(self.path))
        self.first._replace_source_pixels(Image.new("RGB", (8, 8), "red"))
        self.second._replace_source_pixels(Image.new("RGB", (8, 8), "red"))
        self.canvas.image_objects.extend([self.first, self.second])
        self.canvas.selected_object = self.second

    def tearDown(self):
        navigator = self.canvas.file_navigator
        self.canvas.shutdown_preloading()
        self.assertTrue(navigator.wait_for_workers(5))
        self.frame.Destroy()
        wx.Yield()
        self.temp.cleanup()

    def test_delete_and_menu_share_removal_and_preserve_source_and_other_object(self):
        self.canvas.marked_object = self.second
        generation = self.second._work_generation
        with mock.patch.object(self.canvas, "remove_image_object",
                               wraps=self.canvas.remove_image_object) as remove:
            self.canvas.GetEventHandler().ProcessEvent(self.key(wx.WXK_DELETE))
            remove.assert_called_once_with(self.second)
        self.assertEqual(list(self.canvas.image_objects), [self.first])
        self.assertIsNone(self.canvas.selected_object)
        self.assertIsNone(self.canvas.marked_object)
        self.assertEqual(self.second._work_generation, generation + 1)
        self.assertIsNotNone(self.first._original_image)
        self.assertEqual(self.first._original_image.getpixel((0, 0)), (255, 0, 0))
        self.assertIsNone(self.second._original_image)
        self.assertEqual(self.path.read_bytes(), self.source_bytes)
        self.canvas.selected_object = self.first
        with mock.patch.object(self.canvas, "remove_image_object",
                               wraps=self.canvas.remove_image_object) as remove:
            self.frame.on_delete_object(None)
            remove.assert_called_once_with(self.first)
        self.assertEqual(list(self.canvas.image_objects), [])
        self.assertEqual(self.path.read_bytes(), self.source_bytes)

    def test_no_selection_is_strict_noop_even_with_context_and_mark(self):
        self.canvas.selected_object = None
        self.canvas.marked_object = self.first
        self.canvas._context_object_id = self.second.object_id
        before = dict(vars(self.canvas))
        with mock.patch.object(self.canvas, "remove_image_object") as remove, \
                mock.patch.object(self.canvas, "Refresh") as refresh:
            self.canvas.on_key_down(self.key(wx.WXK_DELETE))
            remove.assert_not_called()
            refresh.assert_not_called()
        self.assertEqual(vars(self.canvas), before)
        self.assertEqual(list(self.canvas.image_objects), [self.first, self.second])
        self.assertEqual(self.path.read_bytes(), self.source_bytes)

    def test_alternative_binding_routes_same_command(self):
        alternate = bindings.Binding("F2", ("Ctrl", "Shift"))
        with mock.patch.dict(bindings.COMMAND_BINDINGS,
                             {bindings.REMOVE_SELECTED_OBJECT_COMMAND: alternate}):
            with mock.patch.object(self.canvas, "remove_image_object",
                                   wraps=self.canvas.remove_image_object) as remove:
                self.canvas.on_key_down(self.key(wx.WXK_DELETE))
                self.canvas.on_key_down(self.key(wx.WXK_F2, control=True))
                remove.assert_not_called()
                self.canvas.on_key_down(self.key(wx.WXK_F2, control=True, shift=True))
                remove.assert_called_once_with(self.second)

    def test_text_and_dialog_focus_leave_delete_available(self):
        text = wx.TextCtrl(self.frame, value="editable")
        dialog = wx.Dialog(self.frame, title="Editing")
        dialog_text = wx.TextCtrl(dialog, value="dialog text")
        try:
            for control in (text, dialog_text):
                with self.subTest(control=control):
                    if control is dialog_text:
                        dialog.Show()
                    control.SetFocus()
                    wx.Yield()
                    self.assertIs(wx.Window.FindFocus(), control)
                    with mock.patch.object(self.canvas, "remove_image_object") as remove:
                        # Real delivery to the focused control must not route to removal.
                        control.GetEventHandler().ProcessEvent(self.key(wx.WXK_DELETE))
                        event = self.key(wx.WXK_DELETE)
                        self.canvas.on_key_down(event)
                        self.assertTrue(event.GetSkipped())
                        remove.assert_not_called()
            self.assertIs(self.canvas.selected_object, self.second)
            self.assertEqual(list(self.canvas.image_objects), [self.first, self.second])
        finally:
            dialog.Destroy()
            text.Destroy()
