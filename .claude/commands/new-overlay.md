---
description: Scaffold a new HUD overlay widget in apps/hud/ui/overlays/ with full wiring
allowed-tools: Read, Glob, Grep, Edit, Write
---

Scaffold a new HUD overlay and wire it end-to-end. Read each target file before editing it, and mirror the nearest existing overlay rather than the snippets here, which only name the touch points.

## Overlay types

Ask the user which type they want unless it is obvious (e.g. "same as the pit rejoin overlay" means A).

- **A. MFD page** - `MfdPageBase` subclass in `apps/hud/ui/overlays/mfd/pages/<name>/`. Event-driven only (no `render_frame`). Appears in the MFD carousel and can also run as a standalone window via `StandalonePageHost`. Use for data pages and tables.
- **B. Generic standalone overlay** - `BaseOverlay` subclass in `apps/hud/ui/overlays/<name>/`. Use for everything else (track radar, input telemetry, high-frequency `render_frame` overlays).

Inputs: snake_case name, PascalCase class name, display title, and the events it listens to (B also: event-driven vs high-frequency, extra UDP interactions). Ask if name or class are missing.

## Config fields

**Use the `/add-config-field` skill** for every config field (plan as one group, one approval; it covers schema, `on_settings_change` wiring and tests). Do not restate its steps here. The fields this skill needs:

- **A:** `show_<name>` via `overlay_enable_field(..., mfd_friendly=True, preview_image="assets/overlay-previews/<name-kebab>.png")` and `<name>_show_title` (check_box, same `group`, `"visible": False`). `show_<name>` is restart-required (hud_mgr); the title is edited in the HUD popover and applied live, and is on the restart list too (only Reset to Defaults reaches it). Optional `<name>_interact_udp_action_code` via `udp_action_field` (live, pushed by hud_mgr).
- **B:** `show_<name>` via `overlay_enable_field` (restart-required) and `<name>_toggle_udp_action_code` via `udp_action_field` (live, pushed by hud_mgr), plus one `udp_action_field` per extra interaction.

Put them under the matching `# ====` section of `lib/config/schema/hud/hud.py`. Pair every `show_*` and `*_show_title` with an entry in the `settings_requiring_restart` HUD list in `apps/launcher/subsystems/hud_mgr/hud_mgr.py`. UDP codes go in the field list of the `push_udp_action_codes_change(new_settings, "HUD", [...])` call in the same `on_settings_change`, which applies them live with no restart. The backend and its manager are not touched: the backend forwards every code it does not own to the HUD.

## Steps common to both types

1. **`OverlayId`** - `lib/config/schema/hud/layout.py`: add the enum member (value is the id string, e.g. `"<name>_standalone"` for pages), its `display_name` mapping entry, and a non-overlapping `DEFAULT_OVERLAY_LAYOUT` position. Standalone MFD pages are 400x220 at scale 1; existing pages fill the rows at y=10, y=840 and y=1070, so pick a free slot.
2. **`enabled_overlays_by_id()`** - `lib/config/schema/hud/hud.py`: add `OverlayId.X: self.show_x` (explicit field, no `getattr`).
3. **Preview image** - always create `assets/overlay-previews/<name-kebab>.png` by copying an existing preview and renaming it (e.g. `cp pit-rejoin.png rivals-status.png`). It is a placeholder so the settings UI resolves the path; **tell the user explicitly** that it is a copy they must overwrite with a real screenshot.
4. **`scripts/png.spec`** - add the `qml_file(...)` entry next to the sibling overlays (pages: `qml_file("apps/hud/ui/overlays/mfd/pages/<name>", "<name>_page.qml")`; generic: `qml_file("apps/hud/ui/overlays/<name>", "<name>.qml")`). Do this yourself; the smoke test fails if the QML is missing from the spec.
5. **qmllint** - `poetry run python scripts/qmllint.py <new .qml>` must report 0 warnings (CI uses `--max-warnings 0`). Typical fixes: `pragma ComponentBehavior: Bound`, delegates with their own `id` and `required property`, qualify accesses with the root `id`.
6. **Verify** - `poetry run pylint --rcfile scripts/.pylintrc apps lib` (whole tree, not a sub-path, or relative-import errors appear that CI does not see).

## Type A specifics

- `MfdPageId` member in `lib/config/schema/hud/mfd.py` plus a `DEFAULT_PAGES` entry (use `enabled=False`, next free `position`).
- Page class `apps/hud/ui/overlays/mfd/pages/<name>/<name>_page.py` (MIT header) extending `MfdPageBase` with `OVERLAY_ID`, `KEY`, `PAGE_QML_FILE`, and `STANDALONE_TITLE_FIELD = "<name>_show_title"`. Register handlers in `@final setup_page()` via `@self.on_event(...)` and push data with `set_qml_property`. Optional `on_page_activated()`. `from_ctx(ctx)` and `__init__(ctx, ...)` carry the shared `OverlayCtx` (`ctx.settings`, `ctx.logger`, `self.icons.team_logo()` / `self.icons.tyre_icon()`). If `__init__` takes settings-derived kwargs, set them before `super().__init__` and override `from_ctx`.
- QML `<name>_page.qml`: root must declare `property string title: "<TITLE>"` (both title bars read it), sized `parent ? parent.width : 400` / `220`. For tables, copy `pit_rejoin_page.qml` (icon maps, row delegate) and `pit_rejoin_page.py` (`get_ref_row`, `get_relevant_race_table_rows`).
- Export from `pages/__init__.py` (import + `__all__`), add to `MfdOverlay.PAGES` in `mfd/mfd.py`, and add to `OverlaysMgr.STANDALONE_PAGE_CLASSES` in `apps/hud/ui/infra/overlays_mgr.py` (the manager builds the host from `from_ctx`; there is no per-page register call).
- Interact UDP code (only if requested): follow the "Extra interactions" section below, wired to the existing `mfd_interaction`-style path.

## Type B specifics

- Overlay `apps/hud/ui/overlays/<name>/<name>.py` extending `BaseOverlay` (`__init__(ctx: OverlayCtx)`, passing `ctx` to `super().__init__`) with `QML_FILE`, `OVERLAY_ID = OverlayId.X`; high-frequency: `self.subscribe_hf(<Type>)` + `render_frame()`; event-driven: `@self.on_event("<topic>")` in `__init__`. QML `<name>.qml` copied from `overlays/template_overlay/template_overlay.qml`; its root is `OverlayWindow` (import `"../base"`), never a bare `Window`, and any background colour goes in `backgroundColor`, not `color` (see "Overlay window and opacity" in `apps/hud/README.md`). Export it from `apps/hud/ui/overlays/__init__.py`.
- Add the class to `OverlaysMgr.OVERLAY_CLASSES` in `overlays_mgr.py`; the manager instantiates it when its `OverlayId` is enabled.
- Overlay-specific knobs (only if requested) go in the overlay's own right-click popover, never the launcher: override `custom_popover_settings()` with `Toggle` / `Slider.for_config_field(...)` or `Choice` entries, and apply them in `on_settings_changed()`. Such fields are `"visible": False` and go on the hud_mgr restart list (only Reset to Defaults reaches it); lock saves them. See "Overlay popover" in `apps/hud/README.md`.
- Toggle UDP code: add `"<name>_toggle_udp_action_code": partial(toggle, OverlayId.X)` to `_action_by_field` in `apps/hud/udp_action_dispatcher.py`, and a matching `(field, (TOGGLE, "<oid value>"))` case to `test_bound_code_runs_its_action` in `tests/tests_hud_udp_actions.py`. `test_every_udp_action_field_has_an_action` fails until the table entry exists.

## Extra interactions (beyond toggle)

Add an `OverlaysMgr` method for the action in `apps/hud/ui/infra/overlays_mgr.py` (mirror `next_page` / `mfd_interact`), map the new field to it in `UdpActionDispatcher._action_by_field`, and add the method to `RecordingOverlaysMgr` and a case to `test_bound_code_runs_its_action` in `tests/tests_hud_udp_actions.py`. No dealer route or backend change: the HUD's single `udp-action` route hands every code to the dispatcher.

## Report

List files created and modified (one line each), confirm the qmllint and pylint results, and **state explicitly that the preview PNG is a renamed copy to be overwritten with a real screenshot**. Remind the user that a custom position in `png_config.json` is optional (defaults come from `DEFAULT_OVERLAY_LAYOUT`).
