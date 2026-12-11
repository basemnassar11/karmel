---
version: 1
slug: "karmel-ui-window-py"
primary_target: "karmel/ui/window.py"
related_targets: ["karmel/ui/preview_dialog.py","karmel/ui/cleanup_dialog.py","karmel/ui/repair_dialog.py","karmel/ui/reinstall_dialog.py","karmel/ui/history_dialog.py","karmel/ui/preferences_dialog.py"]
---

# Surface Brief: Karmel UI Overhaul

- **Mode:** Operate
- **Audience:** Everyday Ubuntu desktop users (default Application view) and power users (System Components, Evidence, History, Repair, Reinstall).
- **Primary Targets:** `karmel/ui/window.py`, `karmel/ui/row_text.py`, `karmel/ui/details_text.py`, `karmel/ui/preview_dialog.py`, `karmel/ui/cleanup_dialog.py`, `karmel/ui/repair_dialog.py`, `karmel/ui/reinstall_dialog.py`, `karmel/ui/history_dialog.py`, `karmel/ui/preferences_dialog.py`

## Direction contract

- **THESIS:** Upgrade Karmel from a raw, double-click-hidden single list into a genuine Ubuntu/GNOME master-detail workbench (`Adw.NavigationSplitView`) where every installed item is scannable with icons, honest location/type cues, visible trust evidence, and a direct "Remove…" entry point—never an alarmist PC cleaner.
- **OWN-WORLD:** Native GTK4 + libadwaita ("The Calm Workshop" in `DESIGN.md`): zero custom CSS, zero hardcoded hex colors, stock `boxed-list` / `Adw.PreferencesGroup` cards on canvas, `suggested-action` for constructive tasks, `destructive-action` strictly reserved for the final Removal confirm button.
- **STORY:** The user opens Karmel, scans the unified software inventory with clear icons, Source/location cues (distinguishing `/opt` folders from desktop launchers), and Trust Ratings, inspects Evidence and facts immediately in the side-by-side Details pane, clicks "Remove…" (or double-clicks), reviews the exact simulated Preview, and executes a safe one-shot pkexec Operation.
- **FIRST VIEWPORT:** `MainWindow` opens at `980×680` (with an `Adw.Breakpoint` collapsing the split pane cleanly below `720px`) inside `Adw.NavigationSplitView`: streamlined `Adw.HeaderBar` (`Clean up system`, `History`, `Primary Menu` with `Show system packages` & `Preferences`), collapsible `Adw.Banner`s, search/filter toolbar + item count, a boxed/separated `Gtk.ListView` with icons and explicit action cues, and an always-present Details pane (`Adw.PreferencesPage` cards + header + "Remove…" button, or a calm empty selection state).
- **FORM:** Master-detail workbench + native `Adw.PreferencesPage` 5-state Operation dialogs (confirm bar shown only on `result`); seed: none (pinned) — "Side-by-side split view on desktop, Keep backend data unchanged; show distinguishing type/location cues in the UI, Streamlined GNOME HeaderBar, Fix Operation dialog flow & hierarchy, Empty/filtered states, Stay strictly native GTK4 + libadwaita with zero custom CSS".
- **FINISH:** "unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance"
