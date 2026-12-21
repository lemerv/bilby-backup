# Appearance and Last run facts

How the app looks, and how the Dashboard shows a run's recorded settings. Approved by the
user on 2026-11-15. Light/dark follows macOS automatically.

## Design

`gui/theme.py` owns colours, the application palette, contrast tuning, semantic selectors
and widget-owned appearance bindings. `gui/control_style.py` supplies control metrics and
states. App-owned controls, cards, insets, callouts, sidebar, tabs, toolbar, status bar,
menus and tooltips share the neutral light/dark surfaces. System font, window chrome,
traffic lights, menu bar, file pickers and all existing icon artwork remain native/intact.
Light/dark follows macOS automatically; there is no appearance setting.

Decisions:

- Tan by default; App Settings › Appearance offers seven accents (`pbm.accent`). Accent
  data stays separate from neutrals. Dark mode uses a white fill with dark ink; light mode
  white ink on the accent (the user's choice, about 2.8:1). Hover/pressed, emphasis, focus and selection derive from the accent through lightness
  and contrast tuning. Body, secondary, tertiary and badge text reach 4.5:1; focus reaches
  3:1 on window/card/field/sidebar. Filled-button focus borders use readable fill ink.
- Six static packaged SVGs (check, mixed, arrow in each mode), instead of a writable cache.
  Qt resolves package paths through QSS; Python in the GUI performs no filesystem IO.
  Radio indicators use QSS only.
- Focus observation includes the focused field/list as well as buttons. The filter attaches
  only to that widget, with no application-wide styling event filter. Mouse clicks clear
  keyboard focus outlines even without a focus change. Native focus policies stay intact.
- Photos Backup's status hues remain independent of the accent, including sidebar dots.
  Badge ink adjusts lightness while preserving hue; existing selectable History keeps a
  visible selection tint.
- At the user's request, progress uses an 8px borderless rounded track with a solid fill,
  rather than a pale, bordered selection tint. Light Tan darkens to `#b46e47`
  to reach 3:1 against the track; dark uses white. Qt's loading/retry animation, progress
  range, counts and percentages are unchanged.

The central `#windowBody` explicitly paints its surface with `WA_StyledBackground`.
Without it, the areas behind the setup banner and scroll track are transparent. Regressions cover
that rendered surface.

Refreshes continue to update in place. Badges retain their identity while their kind is
unchanged; presentation properties only re-polish on an actual state transition. Retained
badge/icon bindings update on appearance changes, without changing input values/actions.

## Recorded Last run facts

`Options.summary_parts()` returns option lines, optional schedule and optional unprefixed
folder name. `summary()` builds its existing sentence form from these parts; History,
running Dashboard notes and CLI status keep their text.

Dashboard alone replaces Settings used with **Settings**, **Schedule**, **Destination**
in the same inset position. Each missing category hides through its whole row widget.
Missing options show “not recorded in this log” and hide Schedule/Destination. Destination
wraps and omits the redundant “Exports to” prefix. Current settings never fill log gaps.
Tests cover full, older and absent options, independently absent categories and changing
runs without stale row visibility. Existing summary tests are unchanged.

Offscreen captures can't show live appearance switching, active default buttons, keyboard
navigation across windows, native chrome or file pickers; check those in the app.
