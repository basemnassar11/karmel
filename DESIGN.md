---
name: Karmel
description: Native GTK4 and libadwaita desktop design system for Ubuntu software inventory and safe removal.
colors:
  system-accent: "#3584e4"
  system-accent-hover: "#1c71d8"
  removal-red: "#e01b24"
  removal-red-hover: "#c01c28"
  canvas: "#fafafa"
  card-surface: "#ffffff"
  header-surface: "#ebebeb"
  ink-primary: "#2e3436"
  ink-muted: "#6e7376"
  ink-on-accent: "#ffffff"
  hairline-border: "#d8d8d8"
typography:
  status-title:
    fontFamily: "Ubuntu, Cantarell, system-ui, sans-serif"
    fontSize: "1.5rem"
    fontWeight: 700
    lineHeight: 1.25
  heading:
    fontFamily: "Ubuntu, Cantarell, system-ui, sans-serif"
    fontSize: "0.9375rem"
    fontWeight: 700
    lineHeight: 1.35
  body:
    fontFamily: "Ubuntu, Cantarell, system-ui, sans-serif"
    fontSize: "0.9375rem"
    fontWeight: 400
    lineHeight: 1.4
  caption-dim:
    fontFamily: "Ubuntu, Cantarell, system-ui, sans-serif"
    fontSize: "0.8125rem"
    fontWeight: 400
    lineHeight: 1.35
rounded:
  control: "6px"
  card: "12px"
  dialog: "12px"
spacing:
  xs: "6px"
  sm: "8px"
  md: "12px"
  lg: "18px"
  xl: "36px"
  2xl: "48px"
components:
  button-suggested:
    backgroundColor: "{colors.system-accent}"
    textColor: "{colors.ink-on-accent}"
    typography: "{typography.heading}"
    rounded: "{rounded.control}"
    padding: "8px 16px"
  button-suggested-hover:
    backgroundColor: "{colors.system-accent-hover}"
  button-destructive:
    backgroundColor: "{colors.removal-red}"
    textColor: "{colors.ink-on-accent}"
    typography: "{typography.heading}"
    rounded: "{rounded.control}"
    padding: "8px 16px"
  button-destructive-hover:
    backgroundColor: "{colors.removal-red-hover}"
  button-flat:
    backgroundColor: "transparent"
    textColor: "{colors.ink-primary}"
    rounded: "{rounded.control}"
    padding: "6px"
  inventory-row:
    backgroundColor: "{colors.card-surface}"
    textColor: "{colors.ink-primary}"
    padding: "10px 12px"
  preference-card:
    backgroundColor: "{colors.card-surface}"
    textColor: "{colors.ink-primary}"
    rounded: "{rounded.card}"
    padding: "12px"
  details-sidebar:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink-primary}"
    width: "380px"
    padding: "12px"
---

# Design System: Karmel

## Overview

**Creative North Star: "The Calm Workshop"**

Karmel behaves like a well-kept workbench inside Ubuntu rather than a loud third-party utility. Every Installed Item, Trust Rating, and Preview fact is laid out in stock GTK4 and libadwaita patterns so the user can inspect what is on their machine and confirm irreversible actions with a clear head. Zero custom CSS overrides or bespoke chrome compete with the desktop; the interface inherits the user's Ubuntu/GNOME light mode, dark mode, and system accent automatically.

This restraint is deliberate. Karmel rejects "PC cleaner" scareware—no pulsing red gauges, fake system-health scores, or alarmist alert badges—and rejects web-style gradients, heavy drop shadows, or decorative chrome that fights the native desktop. Urgency is reserved exclusively for real, verified moments: a destructive Removal confirmation, a broken-package Repair banner, or a Protected Item refusal.

**Key Characteristics:**
- Strictly native GTK4 + libadwaita widgets with zero custom `Gtk.CssProvider` styling.
- Flat tonal layering between the window canvas and grouped preference cards.
- Calm utilitarian controls where semantic color signals only primary intent (`suggested-action`) or destructive commitment (`destructive-action`).
- Complete RTL mirroring through logical `start`/`end` alignment and margins across every window and dialog.

## Colors

Karmel delegates its entire palette to libadwaita's semantic system tokens; the frontmatter hex values record Adwaita's light-mode reference baseline, which adapts automatically to Ubuntu's system accent and dark style.

### Primary

- **System Accent** (`#3584e4`, hover `#1c71d8`): Reserved for non-destructive primary commitments (`suggested-action`) such as "Clean up system", "Repair", "Reinstall", "Scan again", and dialog outcome dismissal buttons.
- **Removal Red** (`#e01b24`, hover `#c01c28`): Reserved exclusively for the destructive Removal confirmation button (`destructive-action`) in `PreviewDialog`.

### Neutral

- **Canvas** (`#fafafa`): Primary window and dialog background (`Adw.ApplicationWindow`, `Adw.Dialog`, and the `Adw.NavigationSplitView` inventory and details panes).
- **Card Surface** (`#ffffff`): Elevated content surface for `Gtk.ListView` inventory rows and `Adw.PreferencesGroup` boxed lists.
- **Header Surface** (`#ebebeb`): Top and bottom chrome bars (`Adw.HeaderBar` and dialog confirm bars inside `Adw.ToolbarView`).
- **Ink Primary** (`#2e3436`): Default label text for item names, facts, row titles, and standard buttons.
- **Ink Muted** (`#6e7376`): Applied via GTK's `dim-label` class for subtitles, package sizes, space-freed summaries, fact keys, trust methodology notes, and disabled confirmation reasons.
- **Ink on Accent** (`#ffffff`): High-contrast text on `suggested-action` and `destructive-action` buttons.
- **Hairline Border** (`#d8d8d8`): Subtle 1px structural dividers between list rows, linked toggle segments, and toolbar regions.

### Named Rules

**The Semantic-Only Color Rule.** Never hardcode hex colors or inject custom CSS for UI surfaces; every colored state must come from libadwaita's semantic classes (`suggested-action`, `destructive-action`, `dim-label`) so light, dark, and high-contrast themes work without drift.

**The Single Red Button Rule.** Reserve `destructive-action` solely for the final "Remove" / "Remove completely" confirmation button inside a Preview dialog; never use red styling for Trust Ratings, banners, or row icons.

## Typography

**Display / Body / Label-Mono Fonts:** System UI sans-serif (`Ubuntu, Cantarell, system-ui, sans-serif`) inherited from GNOME/Ubuntu desktop settings, using standard Adwaita weight and opacity roles rather than custom font families.

### Hierarchy

- **Status Title** (Bold 700, 24px / 1.5rem, 1.25 line-height): Centered titles inside `Adw.StatusPage` for scan failures, empty History, Preview errors, and Operation outcomes.
- **Heading** (Bold 700, 15px / 0.9375rem, 1.35 line-height): Applied via GTK's `heading` class to Installed Item titles in inventory rows and button labels.
- **Body** (Regular 400, 15px / 0.9375rem, 1.4 line-height): Standard copy for `Adw.ActionRow` and `Adw.ExpanderRow` titles, selectable fact values in the details sidebar, and progress labels.
- **Caption Dim** (Regular 400, 13px / 0.8125rem, 1.35 line-height): Applied via `dim-label` for row subtitles, sizes, trust explanations, space summaries, and disabled confirm-bar reasons.

## Layout

Karmel follows a calm, predictable desktop rhythm built on a 6px/8px/12px base scale and strict logical alignment (`margin_start`, `margin_end`, `Gtk.Align.START`, `Gtk.Align.END`, `Gtk.PackType.END`) so every layout mirrors cleanly in RTL locales.

- **Main Window (`MainWindow`)**: Opens at `1040×680` (`min-width: 360px`, `Adw.Breakpoint` collapsing at `max-width: 760sp`) inside an `Adw.NavigationSplitView`. The start inventory pane (`440–660px`, `0.58` width fraction) houses its own `Adw.HeaderBar` (`Clean up system`, `History`, `Adw.WindowTitle` with live item-count subtitle, and primary `Gtk.MenuButton` for `Show system packages`, `Scan again`, and `Preferences…`), collapsible `Adw.Banner`s (unavailable Sources and broken-system Repair), a two-row search/sort/filter toolbar (`spacing: 6px–8px`, `margin: 10px 12px`), and a separated `Gtk.ListView` with empty-filter `Adw.StatusPage` recovery. The end `DetailsPane` remains docked beside the list on desktop and pushes full-width with an automatic native Back button when collapsed.
- **Operation Dialogs**: `PreviewDialog` (`500×580`) and `CleanupDialog` (`500×560`); `RepairDialog` and `ReinstallDialog` at `480×520`; `HistoryDialog` at `540×580`; `PreferencesDialog` at `480×420`.
- **Spacing Rhythm**: Tight control groups use `6px` (`xs`), row vertical padding and fact-grid row gaps use `8px–10px` (`sm`), standard padding, column gaps, and card/confirm-bar margins use `12px` (`md`), working/scanning vertical stacks use `14px–18px` (`lg`), and centered progress pages use `24px–36px` (`xl`) inside clamped dialog containers.

## Elevation & Depth

Karmel uses flat tonal layering with no custom drop shadows. Depth is communicated strictly through libadwaita's surface hierarchy: the muted `Canvas` sits behind crisp `Card Surface` preference groups and list views, while `Adw.Dialog` sheets rely on the window manager's native modal elevation.

**Shadow Vocabulary:**
- `none` (in-window surfaces): All inline lists, cards, sidebars, and toolbars rely on tonal contrast and 1px `Hairline Border` dividers rather than box shadows.
- `native-dialog-sheet` (`0 4px 24px rgba(0, 0, 0, 0.14)` compositor reference): Handled automatically by `Adw.Dialog`; never reproduced manually on inline widgets.

**The Flat Workbench Rule.** Never add custom drop shadows or glowing borders to rows, sidebars, or cards; separate hierarchy through `Adw.PreferencesGroup` tonal cards and `12px` spacing.

## Shapes

All geometry follows libadwaita defaults so Karmel feels indistinguishable from built-in Ubuntu GNOME utilities.

- **Controls & Buttons**: Softly rounded corners (`6px` radius) for standard buttons, toggle buttons, search entries, and dropdowns.
- **Linked Segmented Controls**: Adjacent `Gtk.ToggleButton`s inside a `linked` box fuse into a single segmented capsule (used for "Remove" vs "Remove completely") with shared internal 1px dividers and `6px` outer corners.
- **Preference Cards & Dialogs**: Generously rounded containers (`12px` radius) for `Adw.PreferencesGroup` boxed lists and `Adw.Dialog` sheets.
- **Icons**: `48px` application icons in the details pane hero card, `32px` application/Source icons and `14px` trust-shield icons in inventory rows, standard `16px` symbolic icons (`open-menu-symbolic`, `view-sort-descending-symbolic`, `user-trash-symbolic`, `list-remove-symbolic`) in header and row actions, and `32px` spinners on working pages.

## Components

### Suggested & Destructive Action Buttons
High-emphasis rectangular buttons (`6px` radius, `8px 16px` padding) that anchor dialog confirm bars and outcome pages.
- **Suggested (`suggested-action`)**: `System Accent` fill with `Ink on Accent` bold text; used for Cleanup, Repair, Reinstall, Scan again, and outcome buttons.
- **Destructive (`destructive-action`)**: `Removal Red` fill with `Ink on Accent` bold text; used exclusively for Removal confirmation in `PreviewDialog`.
- **States**: Darken on hover (`System Accent Hover` / `Removal Red Hover`), subtle press inset on active, native keyboard focus ring on focus-visible, and reduced opacity with an adjacent `dim-label` reason when insensitive (disabled).

### Flat Icon Button
Unframed icon-only action (`flat` class, `6px` radius, `6px` padding) for secondary row controls such as previewing removal on an inventory row (`user-trash-symbolic`) or removing an AppImage folder in `PreferencesDialog` (`list-remove-symbolic`). Transparent at rest, subtle neutral tint on hover/active, tooltip required.

### Linked Mode Toggle
Centered horizontal `linked` box of two `Gtk.ToggleButton`s ("Remove" and "Remove completely") at the top of `PreviewDialog` (`margin-top: 12px`). Active segment takes a recessed neutral fill; switching modes immediately re-runs the Preview simulation.

### Filter & Search Bar
Two-row toolbar strip (`spacing: 8px`, `margin: 10px 12px`) inside the inventory pane containing an expanding `Gtk.SearchEntry`, Sort `Gtk.DropDown`, and `view-sort-descending-symbolic` `Gtk.ToggleButton` on row 1, and Source and Trust Rating `Gtk.DropDown`s plus an optional checksum-verification status label on row 2. The Trust Rating dropdown stays insensitive with an explanatory tooltip until ratings are available.

### Inventory Row
Full-width `Gtk.ListView` item (`show_separators=True`, `10px 12px` padding, `12px` gap) pairing a `32px` item/Source icon and start-aligned vertical stack (`heading` title + `dim-label` `caption` subtitle with distinguishing location cues for file-based Sources) with end-aligned Trust Rating (`14px` neutral shield icon + label), `dim-label` `numeric` size, and a `flat` `"Preview removal"` button. Single-click selects and populates the Details pane (pushing it on narrow viewports); row activation opens `PreviewDialog`.

### Details Sidebar
End-aligned `Adw.NavigationSplitView` content pane (`DetailsPane`) backed by `Adw.PreferencesPage` tonal cards (`empty` `Adw.StatusPage` prompt until selection). Displays a hero card (`48px` icon, `title-3` name, size/Source subtitle, and an aligned `"Remove…"` pill button beneath the identity row so long names never wrap awkwardly), an `Overview` card (`Adw.ActionRow` `.property` rows with selectable values), a `Trust & Evidence` card (`Trust Rating` and individual `Evidence` rows), and the `TRUST_NOTE` explanation below the card.

### System Banner
Full-width `Adw.Banner` stacked beneath the inventory `Adw.HeaderBar` for machine-level notices: unavailable Sources (informational) and broken dpkg/APT states (with a "Run Repair" action button). Hidden when there is nothing to report.

### Expandable Cleanup & History Group
`Adw.PreferencesGroup` (`12px` rounded card surface) containing `Adw.ExpanderRow` entries. In Previews and Cleanup (`build_cleanup_group`), each row has a prefix `Gtk.CheckButton` (unchecked, insensitive, and `enable_expansion=False` when empty; insensitive when skipped) and expands to `Adw.ActionRow` items; in `HistoryDialog`, each row expands to detail lines and adds a suffix "Reinstall…" button when eligible.

### Operation Dialog & Confirm Bar
Five-state `Adw.Dialog` (`working` → `result` → `operating` → `outcome` / `error`) wrapped in `Adw.ToolbarView` with `bottom_bar_style=Adw.ToolbarStyle.RAISED` and `Adw.PreferencesPage` content. The bottom confirm bar (`12px` margins, `6px` vertical spacing) is shown only on the `result` state and holds a full-width action button above a wrapped `dim-label` explanation whenever confirmation is blocked or conditional.

### Status Page
`Adw.StatusPage` used for scan errors/cancellations, empty History (`document-open-recent-symbolic`), Preview failures, and Operation outcomes, optionally pairing a centered `suggested-action` button below the description.

## Do's and Don'ts

### Do:
- **Do** rely exclusively on stock GTK4 and libadwaita widgets and semantic classes (`heading`, `dim-label`, `suggested-action`, `destructive-action`, `flat`, `linked`) so Ubuntu light, dark, and accent themes stay consistent.
- **Do** use logical `margin_start`/`margin_end`, `Gtk.Align.START`/`END`, and `Gtk.PackType.END` on every container so RTL locales mirror cleanly.
- **Do** pair every insensitive (disabled) confirmation button in a dialog confirm bar with a plain `dim-label` reason underneath it.
- **Do** follow the 5-state Operation dialog flow (`working` → `result` → `operating` → `outcome` / `error`) inside `Adw.ToolbarView` with `480×560` or `480×520` content bounds.
- **Do** keep `6px`, `8px`, and `12px` as the core spacing rhythm across toolbars, list rows, grids, and preference groups.

### Don't:
- **Don't** add custom `Gtk.CssProvider` stylesheets, hardcoded hex colors, gradients, or manual box shadows to in-window widgets.
- **Don't** use `destructive-action` red styling anywhere except the final Removal confirmation button in `PreviewDialog`.
- **Don't** introduce "PC cleaner" visual clichés such as pulsing red gauges, percentage health meters, or alarmist severity badges.
- **Don't** use physical `left`/`right` alignment or margins anywhere in `karmel/ui/`.
- **Don't** replace `GLOSSARY.md` terms with informal synonyms in labels, headings, or status descriptions.
