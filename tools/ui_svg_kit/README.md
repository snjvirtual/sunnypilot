# C3XL UI → SVG / Figma kit

Renders the device UI (big UI 2160×1080, sunnypilot layouts, `C3XL=1`) to one SVG per screen by running the **real UI
code** on a PC against a recording stand-in for raylib (`fake/raylib_nb.py`). Every widget becomes a named SVG group
(`MainLayout / SettingsLayoutSP / CruiseLayout / ListItemSP ...`) and text stays text, so the files import into Figma
as editable layers. Nothing here runs on the device.

    pip install pillow jeepney
    python3 tools/ui_svg_kit/render.py tools/ui_svg_kit/out

Output: `01_home`, `10..22_settings_<panel>` (as on screen), `*_full` (whole scrollable panel), `30_onroad_engaged`
(HUD; the camera image is a grey placeholder).

## Porting a Figma edit back to the device

Layer names are the Python widget classes, so each layer points at its code:

| Figma layer group | Code |
|---|---|
| `Sidebar` | `openpilot/selfdrive/ui/layouts/sidebar.py` |
| `HomeLayoutSP` | `openpilot/selfdrive/ui/sunnypilot/layouts/home.py` (+ `layouts/home.py`) |
| `SettingsLayoutSP` (nav column) | `openpilot/selfdrive/ui/sunnypilot/layouts/settings/settings.py` |
| `<Name>Layout` / `<Name>LayoutSP` panels | `openpilot/selfdrive/ui/sunnypilot/layouts/settings/<name>.py` |
| `ListItemSP`, toggles, buttons | `openpilot/system/ui/sunnypilot/widgets/list_view.py`, `openpilot/system/ui/widgets/` |
| `AugmentedRoadView`, `HudRendererSP` | `openpilot/selfdrive/ui/onroad/`, `openpilot/selfdrive/ui/sunnypilot/onroad/` |

Sizes are device pixels (1:1). Text sizes in Figma are em sizes; the code's `font_size` = Figma size ÷ 1.21 for Inter
(raylib sizes text by ascent+descent, then `FONT_SCALE` 1.242). Colours are the code's `rl.Color(r, g, b, a)`.
Re-render after changing code and compare with the Figma frame.

## Playable prototype (render_proto.py)

    python3 tools/ui_svg_kit/render_proto.py [out_dir]   # default: tools/ui_svg_kit/out_proto

Runs the same UI code, but instead of whole screens it writes the parts a clickable Figma prototype is built from,
plus `manifest.json` describing how they connect:

- one SVG per settings row and per local state of that row (`desc` = description expanded, `toggle` = on/off,
  `sel` = selected option), with the hotspots for the toggle, the option buttons and the row itself;
- where each button leads, found by tapping it in the running app: a dialog (overlay), another settings page, or
  a sub-page (Back returns);
- the settings nav column, panel backgrounds, home, onroad and onroad-with-sidebar screens, and every dialog.

In Figma each row is a component set whose variants switch with Smart Animate (toggles 125 ms linear like the
device's toggle animation, descriptions and option highlights 200 ms ease-out); the settings nav and the panel
content are vertical scroll frames, and the panel content is an auto-layout list, so expanding a description pushes
the rows below it down, as on the device.
