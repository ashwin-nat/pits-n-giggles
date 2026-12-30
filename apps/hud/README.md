# Overlay Architecture (Top-Down Layered Design)

This document describes the internal architecture for the overlay system. The system is built on top of Qt signals and slots.
The system follows a strictly **top-down layered architecture**, where all primary flows move from **external inputs → managers → overlays → MFD pages → UI**.

Only **response signals** flow upward, and these paths are shown as **dotted arrows**.

---

## External Threads (Input Sources)

These threads act as the entry point for all data and control events:

- **IPC Server Thread** (`IpcServerSync`) — receives control commands and req/rep requests from the launcher (lock, opacity, layout, heartbeat, shutdown).
- **HUD Dealer Thread** (`IpcDealerClient`) — receives the UDP action codes the backend forwards (`udp-action {code}`) via the ZeroMQ broker. `UdpActionDispatcher` maps each code to its overlay action (toggle visibility, next/prev MFD page, MFD interact, cycle the input overlay reference lap) from the HUD's own settings.
- **IPC Subscriber Thread** (`IpcSubscriberSync`) — receives real-time data updates from the backend (race-table-update, stream-overlay-update, reference-laps-update).

---

## L1 — OverlaysManager

Abstracts the external threads away from Qt related stuff.
Provides purpose-specific convenience methods using the WindowManager APIs.

It also owns the input overlay's reference lap mode (off, personal best, session best; no personal best in Time Trial).
Every session starts in the mode set by `input_overlay_default_reference` (off by default; PB becomes SB in Time Trial),
and a press changes it until the session ends. Each start or press that selects a mode starts a short-lived
thread that fetches the lap from the backend (`reference-lap-request` over the dealer), because the dealer thread
that runs the action must not block. Every press and session change bumps a sequence number,
and a reply to an older one is dropped.
`reference-laps-update` says which laps are the best ones now. When the selected one changes, the lap is fetched again,
and the old one stays on screen until the new one arrives. It also names the followed car: when that changes in
PB mode, as when spectating another car, the old lap is cleared and the new car's is fetched. `ReferenceTracker` holds this state, without Qt.
The mode and the lap are sent to the input overlay as unicast events.

---

## L2 — WindowManager

Inits and runs the overlay windows, while providing means of communicating with the windows.

### WindowManager API
- `emit_event()` — send data to every overlay that handles the topic (per-topic signal
  proxy; overlays that don't handle it are never connected, let alone woken). For a state
  topic, publishes to that topic's mailbox slot and emits a payload-less doorbell instead
  of carrying the data directly.
- `unicast_event()` — send commands to a specific overlay, same per-topic proxy
- `take_state_topic()` / `replay_state_topic()` — pull a state topic's mailbox for a given
  overlay, coalescing (or unconditionally, for replay-on-show)
- `send_high_freq_data()` — publish high-frequency sensor data to the per-type mailbox (skipped if unsubscribed)
- `get_latest_hf_data()` — pull the latest published snapshot for a given HF type
- `request()` — synchronous request/response mechanism
- `commit_settings()` — apply popover edits to the live settings and broadcast them (GUI thread)
- `get_edited_settings()` — the fields edited since startup, for the lock reply

### WindowManager Signals
- one `_TopicSignal` per event type an overlay handles — only overlays that handle that
  event are connected to it
- `mgmt_request_signal`
- `mgmt_response_signal`
- `_response_data`

---

## QmlBridge (pure Python, no QObject)

Conceptually pure-Python base shared by both overlays and pages (only references QObject
for typing convenience):

- **Stats** — single `EventCounter` per component; `get_stats()`, `_track_event()`
- **Diff-cached property writes** — `set_qml_property(name, value)`, `invalidate_qml_cache()`,
  `_on_target_changed()` (clears cache on target swap)
- **Event handler registry** — `on_event(name)` decorator (always guarded on `_qml_target is not None`),
  `dispatch_event(name, data)`, `get_handled_event_types()`
- **Abstract hook** — `_qml_target` property (private); overlays return the root `QQuickWindow`,
  pages return the active `QQuickItem`; external code must use `set_qml_property()` and
  `dispatch_event()` rather than accessing `_qml_target` directly

---

## L3 — BaseOverlay

`BaseOverlay(QmlBridge, QObject)` owns the window and the process-facing transport:

- IPC slots `_handle_cmd` / `_handle_request`, `response_signal`
- Recipient filtering, visibility gating, cmd-pipeline latency tracking
- HF channel: `subscribe_hf`, `get_latest_hf_data` — pulls straight from `WindowManager`'s
  shared mailbox (no per-sample cross-thread signal; seq/loss accounting lives at the write site)
- Frame timer (`refresh_interval_ms`, `render_frame()`) — event-driven vs frame-driven is a
  **constructor parameter**, never a base-class choice
- Default handlers: `__set_global_opacity__`, `get_window_stats`, `__set_visibility__`, etc.
- `_qml_target` → `self._root` (the `QQuickWindow`)

Concrete overlays subclass `BaseOverlay` directly (e.g. `TimingTowerOverlay`, `TrackRadarOverlay`,
`HudOverlay`, `MfdOverlay`, `StandalonePageHost`).

### Overlay window and opacity

Every overlay's root QML is `OverlayWindow` (`overlays/base/OverlayWindow.qml`), never a bare
`Window`. Children declared in it go into its `contentLayer`.

- **Content opacity** (`contentOpacity`) is the overlay's opacity level. It is group opacity on
  `contentLayer`; the layer is only enabled below 100%.
- **Window opacity** is only the fade in/out, between 0 and 1.
- The unlock border (`OverlayBorder.qml`) is a sibling of `contentLayer`, so the border, corner
  handles and hover name always draw at full alpha.
- A background colour goes in `backgroundColor`, not the window `color`, which content opacity
  does not reach.

`BaseOverlay.opacity` is read-only and resolves to the overlay's `opacity_override.value` when the
override is enabled, otherwise the global value (`_global_opacity`, set by
`__set_global_opacity__`). Every apply site reads it, so `set_opacity()` only writes a number.

- The override lives on `self.config` and is saved on lock through `get_window_info()`; reset sends
  the default override via `__set_config__`.
- Track radar: content opacity stays at 1 and the resolved value goes to the QML `baseOpacity`,
  because its QML already picks between base and idle opacity. Idle is capped at base there, so an
  idle at or above the radar's opacity is ignored; no config rule ties the two.

### Overlay popover (per-overlay settings)

Settings that belong to one overlay are edited in that overlay's right-click popover while unlocked,
never in the launcher. Settings shared by all overlays, such as the global opacity, are in the launcher's Settings window.

- Overlays **declare** their settings as data (`overlays/base/overlay_settings.py`: `Toggle`,
  `Slider`, `Choice` (drop-down), `Note` (conditional warning), `Text` (static line), `Pager` (title
  between arrows), `Divider`),
  with values read through callables. They never touch the popover.
- A `Toggle`, `Slider` or `Choice` with a tooltip gets an ⓘ after its label. For a config field the text is the
  schema's `ext_info` and per-option `tooltips`; pass `tooltip=` for a control without a field, or to override it.
- `BaseOverlay.popover_settings()` is final: the opacity override, then a divider and
  `custom_popover_settings()`, which an overlay overrides to add its own (default: none).
- `OverlayPopover` (`infra/overlay_popover.py`, one instance owned by `WindowManager`) renders the
  list, applies each change live, then re-reads every value. `WindowManager.refresh_overlay_popover()`
  re-reads on a global opacity change or reset while it is open.

A control tied to a config field (`for_config_field()`, or `Choice.field`) follows one path:

1. The popover passes `{field: value}` to `WindowManager.commit_settings()`. A slider only previews
   through `on_change` while dragged (if it has one), and commits on release.
2. `SettingsStore` (`infra/settings_store.py`), the HUD's live copy of the settings, validates it.
3. `__settings_changed__` reaches every overlay, hidden or not, as `on_settings_changed(settings)`,
   including the one being edited. Each re-applies its own fields; unchanged QML writes are skipped.
4. On lock the HUD replies with the edited fields as `overlay_settings` next to `layout`; the
   launcher validates the merged settings and saves them.

MFD pages implement `custom_popover_settings()` and `on_settings_changed()` the same
way, so one page edits the same in the MFD and in its standalone window. The standalone popover lists
its title toggle, then the page's settings. The MFD popover lists the current page's settings under a
`Pager`, whose arrows step the MFD through every page but the collapsed one. It rebuilds on any page
change (`WindowManager.rebuild_overlay_popover()`).

A field edited this way is `"visible": False` in the schema and stays on the launcher's HUD restart
list: lock saves skip that check, so only Reset to Defaults reaches it, and the HUD must restart to pick
that up.

---

## L4 — Overlay Implementations

### Generic standalone overlays (subclass `BaseOverlay` directly)

Use for displays that will never live inside the MFD:

- **Lap Timer Overlay** — event-driven
- **Timing Tower Overlay** — event-driven
- **Track Map Overlay** — event-driven
- **Input Telemetry Overlay** — high-frequency frame-driven
- **Circuit Info Overlay** — high-frequency frame-driven
- **Track Radar Overlay** — high-frequency frame-driven
- **HUD Overlay** — high-frequency frame-driven

### MFD hosts (also subclass `BaseOverlay`)

- **`MfdOverlay`** — the MFD carousel; constructs and hosts N `MfdPageBase` instances, routes
  events to the active page via `dispatch_event`, composes `__PAGES__` stats. On every page
  switch, replays the latest mailbox snapshot for each topic the newly activated page
  handles (`replay_state_topic`) — the page-switch counterpart of `BaseOverlay`'s
  replay-on-show, since the MFD window itself never goes invisible when cycling pages.
- **`StandalonePageHost`** — generic host that shows exactly one `MfdPageBase` in its own
  always-on-top window (`standalone_wrapper.qml`); written once, never subclassed

---

## L5 — MfdPageBase

`MfdPageBase(QmlBridge)` — hostable content with no window and no transport. Pages receive
events exclusively through their host calling `dispatch_event`.

- `KEY`, `PAGE_QML_FILE`, `OVERLAY_ID` class attributes
- `STANDALONE_TITLE_FIELD` — the HUD field behind the standalone window's title bar toggle
- Page-item lifecycle: `_on_page_activated`/`_on_page_deactivated` (internal state-clearers,
  each calling the matching empty public hook), `is_active`
- `_qml_target` → `self._page_item` (the active `QQuickItem`)
- `setup_page()` — abstract; concrete pages override with `@final`, register `@self.on_event`
  handlers, initialise business state
- `on_page_activated()` / `on_page_deactivated()` — optional overrides; called after the
  internal state-clearer has already run

### Concrete pages (subclass `MfdPageBase` and nothing else)

`FuelInfoPage`, `TyreInfoPage`, `LapTimesPage`, `WeatherForecastPage`, `TyreSetsPage`,
`PaceCompPage`, `PitRejoinPredictionPage`, `TrafficMonitorPage`, `CollapsedPage`

**Decision rule**: "Could a user want this inside the MFD?" → subclass `MfdPageBase` (a
standalone window comes free via `StandalonePageHost`). Otherwise → subclass `BaseOverlay`
directly.

---

## Architecture Diagram

![Architecture Diagram](../../docs/hud-arch-diagram.png)

---

## Response Flow

Overlays may emit responses upward:

1. Overlay emits → `response_signal`
2. WindowManager stores → `_response_data`
3. OverlaysManager retrieves it via `perform_request()`

This is the **only upward flow** in an otherwise top-down architecture.

---

## Design Principles

* Strict vertical layering — pages never own windows; windows never know about page internals
* Unidirectional top-down flow
* Composition over inheritance — `MfdOverlay` and `StandalonePageHost` *contain* pages
* Registry-based extensibility — event handlers registered via `@self.on_event`
* `QmlBridge` keeps stats and property caching at the innermost level so both overlays and
  pages share the same infrastructure without duplication
