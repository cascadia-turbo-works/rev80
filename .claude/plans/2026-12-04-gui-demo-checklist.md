# GUI demo and verification checklist, 2026-12-04

Branch `feat/plot-setup` after the merges of `feat/r47-settling` and
`feat/rpm-trend-quality`. Set-up: 4824A, AWG loopback on A, tachometer on
G, 500 mV/g sensors on B to D.

## A. Page editing on the main window (R80)

- [ ] Ctrl+L, or the **Edit layout** tab: the tab reads **Done editing**
      in the warning colour; each frame shows its chart card.
- [ ] **+** adds a page "View n". Rename it; select a preset layout.
- [ ] Split a frame horizontal, then vertical; close a frame. The layout
      shows `custom`.
- [ ] Put a pane in an empty frame; make a new pane from the frame list.
- [ ] Drag a frame edge, in and out of edit mode. Restart: the ratios stay.
- [ ] Start a Monitor Mode recording, then edit the layout: the editor is
      not locked, and the recording gets every frame. Stop. Browse the
      session: it shows the layout from the start of the recording.
- [ ] Load a file, edit its layout, connect the device: `charts.yaml` and
      the live layout do not have the file's layout.

## B. RPM trend with flagged points (R77)

- [ ] G as the tachometer, machine steady: one line, no open circles.
- [ ] Change the machine speed (or a startup or coastdown): the points
      in the change are on the line with an open circle and a 10-90 %
      bar; the quality text reads `unsteady`.
- [ ] During the change, the speed gate is closed: no trend, baseline or
      alarm input on the vibration channels.
- [ ] Save, load: the flagged points and bars come back.

## C. Tachometer drift at 1 % (R63)

- [ ] A speed change of about 1 % in one frame shows `unsteady`; a steady
      machine stays `ok`.

## D. Band edges (R35)

- [ ] Siggen on A, 10 Hz sine, band 10 to 1000 Hz, F_max 1000 Hz: the
      overall reads about 0.94 of the sine RMS (−0.55 dB).
- [ ] 1000 Hz: about 0.99 (−0.10 dB). 9 Hz: about 0.80. 7 Hz: near zero.

## E. Frame time from the first frame (R47)

- [ ] Start a stream: the first trend point and the waterfall start at
      0 s.
- [ ] Unplug and replug: the trend shows a jump for the gap, not a
      restart at 0 s.

## F. Continuous buffer, phases A to C and F (merged 2026-12-04)

- [ ] **Capture** button (was **Single**): it shows `Capturing k/n`,
      discards the first 2 frames, stops with the cache full (about
      2 s more than the cache depth at 1 s frames), a second click stops
      early, refused during a monitor recording.
- [ ] **Runout** tab: Start sets DC coupling, the trend and the range
      show, 1x marks from G show; Stop and the dialog close give back the
      coupling.
