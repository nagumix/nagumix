# NaguMIX user guide

NaguMIX opens a canvas where image files can be dropped, arranged, cropped,
and exported. Most commands are available from the canvas or image context
menu.

## Images and layout

An empty canvas displays **Drop images here**, with hints for **Add Images...**
and the exit keys. The outlined drop zone is decorative: the entire canvas
accepts file drops and right clicks, including outside the border. The icon
and keycaps are hints, not buttons. The guide disappears when an image loads
successfully and returns after the last image is removed. Failed or canceled
loads leave it available; loading and error cards appear above it. Off-canvas
images still count as loaded. Guidance never appears in exports or saved state.

Right-click **Add Images...** or press **Ctrl+O** (**Command+O** on macOS)
with canvas focus to open the native multi-file chooser. Chosen images enter
the same asynchronous loading flow as drops, starting at the canvas center.
Canceling the chooser leaves the canvas and selection unchanged. The command
also remains available when images are already present. These instructions
describe the current source; older executable builds may have different controls.

- Drop common still-image formats, AVIF, or GIF files onto the canvas. Source
  environments can also decode HEIC/HEIF when the user has independently
  supplied a compatible optional decoder; the default Windows package does not
  include one. Loading progress and failures appear on the canvas.
- Click an image to select it and drag to move it. White handles resize the
  visible frame while keeping the image scale fixed.
- When a reduced frame hides part of an image, hover inside it and drag the
  compact four-arrow grip to reposition the image beneath the frame.
- Use `+` and `-`, or `Ctrl` plus the vertical mouse wheel, to zoom the selected
  image. An explicit zoom first restores the full frame.
- Use the context menu to duplicate, delete, reset, mark and swap images, or to
  arrange the complete canvas with or without resizing.

Right-click an image or empty canvas and choose an **Arrange All** command.
Confirm the change to apply it to all images. Adding an image later leaves
the layout in place.

- **No Resize** moves images at their current sizes. If they do not fit,
  try smaller gaps or choose one of the resizing options.
- **Prioritize Visibility** gives priority to the smallest displayed areas
  so small images stay easier to see.
- **Prioritize Fill** aims to cover more of the canvas. Some images may
  end up larger than others.

Both resizing options preserve crops and proportions. They can enlarge
images beyond their original scale, up to 200%, only if doing so covers
at least 10 percentage points more of the canvas.

**Settings → Arrangement** controls the gap between images and the outer margin
on all four sides. Both start at 0 px. Existing values stay in effect until you
change them or save a reset. The next **Arrange All** uses your settings. Zero
allows edges to touch, though some canvas space may remain unused.

## Navigation and animation

The vertical mouse wheel navigates adjacent files when wheel navigation is
enabled. Right-click an image or the canvas and choose **Cycling order**
to change the order immediately without moving images. The same choice
appears in **Settings → Navigation**, alongside the preload controls.

Animated GIFs start paused. Hover near the bottom of a GIF to show its controls.
`Space` toggles playback and `,` and `.` step frames. **Stop** pauses and returns
to frame one. Playing again starts a fresh set of repeats.

The counter shows the displayed frame. Elapsed time shows when that frame
starts and returns to zero on each pass. The total includes the last frame
once. Dashes mean timing is unavailable. The timeline gives each frame equal
space. Click to seek or drag to preview and release on an exact frame.
**Seeking** shows the pending target while the last displayed frame stays
available for saving, duplication and export.

**Pin** keeps one bar visible when you move away. Use **Show Animation Controls**
on another GIF to transfer it. Unpin to resume fading or use **Hide** to
unpin and dismiss the bar. Leave and re-enter the hover area or use the
context menu to reopen it. Pins last only for this session and
do not affect playback.
Use Tab or Shift+Tab to move between controls and Space or Enter to activate
a button. On the timeline, use Left/Right to step or Home/End to jump.

## Save and export

Save Canvas State writes JSON describing source paths and object transforms.
Loading is transactional: the existing canvas remains until every referenced
source has been decoded successfully. Optional file-identification metadata is
best-effort and is not proof of authenticity. A save with images on a network
share can occasionally succeed with a warning about missing fingerprints.
The affected entries are still saved. Review **Last notification…** for details.

Adding images, loading or saving a canvas and exporting show a card with
**Cancel** as work begins. If work continues for 300 ms, the canvas dims
and a strip moves beneath the progress text. The strip indicates activity.
Counts refer to the current step. Neither effect appears in the output.

Export Canvas writes PNG, JPEG, WebP, or BMP from the accepted canvas snapshot.
Saving and export use sibling temporary files and replace the destination only
after successful completion. Cancellation or failure before replacement
preserves an existing destination.

## Settings

Settings provides Appearance, Navigation, Arrangement, Advanced, and Licensing
pages. **Reset to Defaults** resets the draft across all pages, including
the canvas background (`#303030`). Choose **Save** to apply the draft.
**Cancel**, Escape or closing the dialog keeps your saved settings,
including any custom colors. Licensing texts are bundled locally and do not require
network access.

Under **Appearance**, **Status duration** controls zoom and wraparound messages.
**Operation notifications** controls summaries after adding images, loading a
canvas, saving or exporting. Successes disappear after 2.5 seconds by default.
Warnings, partial results and errors wait for a click unless you enable
**Auto-hide warnings and errors**. Both durations accept 0.5 to 60 seconds
in tenths. Changes apply to newly shown summaries. Running jobs and confirmation
dialogs stay visible.

To reread a warning or error, right-click the canvas or use **Shift+F10** on
Windows and choose **Last notification…**. This shows the latest such summary
for each operation in the current session. A later success leaves it available.

The settings file is `nagumix_settings.ini` in the current working directory.
It can contain local paths and should not be committed.

## Keyboard summary

| Input | Action |
| --- | --- |
| `Esc` or `X` on the canvas | Exit |
| `Ctrl+O` (`Command+O` on macOS) | Add Images... |
| `+` / `-` | Zoom selected image |
| `,` / `.` | Previous/next GIF frame |
| `Space` | Toggle selected GIF or focused control |
| `Ctrl` + vertical wheel | Zoom selected image |
| Vertical wheel | Navigate files when enabled |
