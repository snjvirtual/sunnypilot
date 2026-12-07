import os
import numpy as np
import raylib_nb as rl
from openpilot.cereal import log
from openpilot.cereal.visionipc import VisionStreamType
from openpilot.selfdrive.ui import UI_BORDER_SIZE
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.selfdrive.ui.onroad.alert_renderer import AlertRenderer
from openpilot.selfdrive.ui.onroad.driver_state import DriverStateRenderer
from openpilot.selfdrive.ui.onroad.hud_renderer import HudRenderer
from openpilot.selfdrive.ui.onroad.model_renderer import ModelRenderer
from openpilot.selfdrive.ui.onroad.navigation import NavigationPanel
from openpilot.selfdrive.ui.onroad.nav_map_view import NavMapView
from openpilot.selfdrive.ui.onroad.cameraview import CameraView
from openpilot.system.ui.lib.application import gui_app
from openpilot.common.transformations.camera import DEVICE_CAMERAS, DeviceCameraConfig, view_frame_from_device_frame
from openpilot.common.transformations.orientation import rot_from_euler
from openpilot.sunnypilot.c3xl import settings as c3xl_settings
from openpilot.sunnypilot.c3xl.traffic_stop import StopGlow, TrafficStopDetector, glow_alpha
from openpilot.sunnypilot.navd.nav_screen import is_tap
from openpilot.sunnypilot.navd.route_slot import route_message

C3XL = os.environ.get("C3XL") == "1"

if gui_app.sunnypilot_ui():
  from openpilot.selfdrive.ui.sunnypilot.onroad.alert_renderer import AlertRendererSP as AlertRenderer
  from openpilot.selfdrive.ui.sunnypilot.onroad.augmented_road_view import BORDER_COLORS_SP, AugmentedRoadViewSP
  from openpilot.selfdrive.ui.sunnypilot.onroad.driver_state import DriverStateRendererSP as DriverStateRenderer
  from openpilot.selfdrive.ui.sunnypilot.onroad.hud_renderer import HudRendererSP as HudRenderer
  from openpilot.selfdrive.ui.sunnypilot.ui_state import OnroadTimerStatus

OpState = log.SelfdriveState.OpenpilotState
CALIBRATED = log.ExtrinsicsCalibration.Status.calibrated
NARROW_ROAD_CAM = VisionStreamType.VISION_STREAM_NARROW_ROAD
WIDE_CAM = VisionStreamType.VISION_STREAM_WIDE_ROAD
DEFAULT_DEVICE_CAMERA = DEVICE_CAMERAS["tici", "ar0231"]

BORDER_COLORS = {
  UIStatus.DISENGAGED: rl.Color(0x12, 0x28, 0x39, 0xFF),  # Blue for disengaged state
  UIStatus.OVERRIDE: rl.Color(0x89, 0x92, 0x8D, 0xFF),  # Gray for override state
  UIStatus.ENGAGED: rl.Color(0x16, 0x7F, 0x40, 0xFF),  # Green for engaged state
  **BORDER_COLORS_SP,
}

WIDE_CAM_MAX_SPEED = 5.0  # m/s (11 mph)
ROAD_CAM_MIN_SPEED = 10.0  # m/s (22 mph)
# snjvirtual C3XL: the glow when the model has decided to stop at a light ahead (amber) or is waiting at it (red)
STOP_GLOW_COLORS = {StopGlow.AMBER: (255, 176, 0), StopGlow.RED: (235, 30, 30)}
STOP_GLOW_LAYERS = ((14, 0.55), (30, 0.30), (52, 0.14))  # (width px inside the border, alpha)
INF_POINT = np.array([1000.0, 0.0, 0.0])


class AugmentedRoadView(CameraView, AugmentedRoadViewSP):
  def __init__(self, stream_type: VisionStreamType = VisionStreamType.VISION_STREAM_NARROW_ROAD):
    CameraView.__init__(self, "camerad", stream_type)
    AugmentedRoadViewSP.__init__(self)
    self._set_placeholder_color(BORDER_COLORS[UIStatus.DISENGAGED])

    self.device_camera: DeviceCameraConfig | None = None
    self.view_from_calib = view_frame_from_device_frame.copy()
    self.view_from_wide_calib = view_frame_from_device_frame.copy()

    self._matrix_cache_key = (0, 0.0, 0.0, stream_type)
    self._cached_matrix: np.ndarray | None = None
    self._content_rect = rl.Rectangle()

    self.model_renderer = ModelRenderer()
    self._hud_renderer = HudRenderer()
    self.alert_renderer = AlertRenderer()
    self.driver_state_renderer = DriverStateRenderer()
    self.navigation_panel = NavigationPanel()  # snjvirtual C3XL: Navigation (Alpha) turn panel and map
    self.nav_map_view = NavMapView() if C3XL else None  # snjvirtual C3XL: full-screen navigation map (Settings > Display)
    self.traffic_stop = TrafficStopDetector()  # snjvirtual C3XL: red/amber glow when stopping for a light
    self.stop_glow = StopGlow.NONE
    self._stop_glow_t = 0.0
    self._press_pos: tuple[float, float] | None = None

  def _render(self, rect):
    # Only render when system is started to avoid invalid data access
    if not ui_state.started:
      return

    self._switch_stream_if_needed(ui_state.sm)

    # Update calibration before rendering
    self._update_calibration()
    self._update_stop_glow()

    # Create inner content area with border padding
    self._content_rect = rl.Rectangle(
      rect.x + UI_BORDER_SIZE,
      rect.y + UI_BORDER_SIZE,
      rect.width - 2 * UI_BORDER_SIZE,
      rect.height - 2 * UI_BORDER_SIZE,
    )

    # Enable scissor mode to clip all rendering within content rectangle boundaries
    # This creates a rendering viewport that prevents graphics from drawing outside the border
    rl.begin_scissor_mode(
      int(self._content_rect.x),
      int(self._content_rect.y),
      int(self._content_rect.width),
      int(self._content_rect.height)
    )

    # snjvirtual C3XL: with Full-Screen Navigation Map on and a route, the map takes the camera's place (the HUD and alerts stay)
    show_map = self.nav_map_view is not None and self.nav_map_view.show()
    if show_map:
      self.nav_map_view.render(self._content_rect)
    else:
      # Render the base camera view
      super()._render(self._content_rect)

      # Draw all UI overlays
      self.model_renderer.render(self._content_rect)
      AugmentedRoadViewSP.update_fade_out_bottom_overlay(self, self._content_rect)
    self._hud_renderer.render(self._content_rect)
    if C3XL and not show_map and ui_state.navigation_enabled and ui_state.nav_destination_set:
      panel_width = min(380.0, self._content_rect.width * 0.32)
      panel_height = min(620.0, self._content_rect.height * 0.70)
      self.navigation_panel.render(rl.Rectangle(
        self._content_rect.x + self._content_rect.width - panel_width - 24,
        self._content_rect.y + (self._content_rect.height - panel_height) / 2,
        panel_width,
        panel_height,
      ))
    self.alert_renderer.render(self._content_rect)
    self.driver_state_renderer.render(self._content_rect)

    # Custom UI extension point - add custom overlays here
    # Use self._content_rect for positioning within camera bounds

    # End clipping region
    rl.end_scissor_mode()

    # Draw colored border based on driving state
    self._draw_border(rect)

  def _handle_mouse_press(self, pos):
    if not C3XL:
      if self._click_callback is not None:
        self._click_callback()
      return
    self._press_pos = (pos.x, pos.y)

  def _handle_mouse_release(self, pos):
    # snjvirtual C3XL: the sidebar toggles on a tap's release, so a swipe (to or from the map, layouts/main.py) or a tap on a saved
    # place tile does not also toggle it. Upstream toggles on press.
    if not C3XL:
      return
    press, self._press_pos = self._press_pos, None
    if self.nav_map_view is not None and self.nav_map_view.consumed_tap:
      return
    if is_tap(press, (pos.x, pos.y)) and self._click_callback is not None:
      self._click_callback()

  def _update_stop_glow(self):
    """snjvirtual C3XL: feed the model's plan, speed and radar leads to the traffic-light stop detector."""
    sm = ui_state.sm
    dt = 1.0 / max(gui_app.target_fps, 1)
    self._stop_glow_t += dt
    cs = sm['carState']
    active = ui_state.started and str(cs.gearShifter) != 'park'
    model = sm['modelV2'] if sm.updated['modelV2'] else None
    leads = []
    if sm.alive['radarState']:
      leads = [lead.dRel for lead in (sm['radarState'].leadOne, sm['radarState'].leadTwo) if lead.status]
    route = route_message(sm) if C3XL else None
    signal = float(route.signalDistance) if route is not None and route.signalDistance < 10000.0 else None
    self.stop_glow = self.traffic_stop.update(dt, cs.vEgo, model.velocity.x if model else None,
                                              model.position.x if model else None, leads, active, signal_ahead=signal)

  def _draw_border(self, rect: rl.Rectangle):
    rl.draw_rectangle_lines_ex(rect, UI_BORDER_SIZE, rl.BLACK)
    border_roundness = 0.12
    border_color = BORDER_COLORS.get(ui_state.status, BORDER_COLORS[UIStatus.DISENGAGED])
    border_rect = rl.Rectangle(rect.x + UI_BORDER_SIZE, rect.y + UI_BORDER_SIZE,
                               rect.width - 2 * UI_BORDER_SIZE, rect.height - 2 * UI_BORDER_SIZE)
    glow = STOP_GLOW_COLORS.get(self.stop_glow)
    if glow is None:
      rl.draw_rectangle_rounded_lines_ex(border_rect, border_roundness, 10, UI_BORDER_SIZE, border_color)
      return
    # snjvirtual C3XL: stopping for a light: the border turns amber / red and glows into the picture (camera or map)
    a = glow_alpha(self.stop_glow, self._stop_glow_t)
    rl.draw_rectangle_rounded_lines_ex(border_rect, border_roundness, 10, UI_BORDER_SIZE,
                                       rl.Color(glow[0], glow[1], glow[2], int(255 * a)))
    c = self._content_rect
    for width, alpha in STOP_GLOW_LAYERS:  # raylib draws rounded lines outward, so inset each layer by its width
      inner = rl.Rectangle(c.x + width, c.y + width, c.width - 2 * width, c.height - 2 * width)
      rl.draw_rectangle_rounded_lines_ex(inner, border_roundness, 10, width, rl.Color(glow[0], glow[1], glow[2], int(255 * alpha * a)))

  def _switch_stream_if_needed(self, sm):
    # snjvirtual (Mr-One): Settings > Visuals > Road Camera View picks Auto (upstream's switch), Wide or Standard
    mode = c3xl_settings.road_camera_view_mode()
    target = c3xl_settings.camera_stream_target(mode, self.stream_type, sm['carState'].vEgo,
                                                sm['carParams'].openpilotLongitudinalControl, self.available_streams,
                                                WIDE_CAM, NARROW_ROAD_CAM, WIDE_CAM_MAX_SPEED, ROAD_CAM_MIN_SPEED)

    if self.stream_type != target:
      self.switch_stream(target)

  def _update_calibration(self):
    # Update device camera if not already set
    sm = ui_state.sm
    if not self.device_camera and sm.seen['narrowRoadCameraState'] and sm.seen['deviceState']:
      self.device_camera = DEVICE_CAMERAS[(str(sm['deviceState'].deviceType), str(sm['narrowRoadCameraState'].sensor))]

    # Check if camera calibration data is available and valid
    if not (sm.updated["extrinsicsCalibration"] and sm.valid['extrinsicsCalibration']):
      return

    calib = sm['extrinsicsCalibration']
    if len(calib.rpyCalib) != 3 or calib.calStatus != CALIBRATED:
      return

    # Update view_from_calib matrix
    device_from_calib = rot_from_euler(calib.rpyCalib)
    self.view_from_calib = view_frame_from_device_frame @ device_from_calib

    # Update wide calibration if available
    if hasattr(calib, 'wideFromDeviceEuler') and len(calib.wideFromDeviceEuler) == 3:
      wide_from_device = rot_from_euler(calib.wideFromDeviceEuler)
      self.view_from_wide_calib = view_frame_from_device_frame @ wide_from_device @ device_from_calib

  def _calc_frame_matrix(self, rect: rl.Rectangle) -> np.ndarray:
    # Check if we can use cached matrix
    cache_key = (
      ui_state.sm.recv_frame['extrinsicsCalibration'],
      self._content_rect.width,
      self._content_rect.height,
      self.stream_type
    )
    if cache_key == self._matrix_cache_key and self._cached_matrix is not None:
      return self._cached_matrix

    # Get camera configuration
    device_camera = self.device_camera or DEFAULT_DEVICE_CAMERA
    is_wide_camera = self.stream_type == WIDE_CAM
    intrinsic = device_camera.wide_road.intrinsics if is_wide_camera else device_camera.narrow_road.intrinsics
    calibration = self.view_from_wide_calib if is_wide_camera else self.view_from_calib
    zoom = 2.0 if is_wide_camera else 1.1

    # Calculate transforms for vanishing point
    calib_transform = intrinsic @ calibration
    kep = calib_transform @ INF_POINT

    # Calculate center points and dimensions
    x, y = self._content_rect.x, self._content_rect.y
    w, h = self._content_rect.width, self._content_rect.height
    cx, cy = intrinsic[0, 2], intrinsic[1, 2]

    # Ensure zoom views the whole area
    zoom = max(zoom, w / (2 * cx), h / (2 * cy))

    # Calculate max allowed offsets with margins
    margin = 5
    max_x_offset = max(0.0, cx * zoom - w / 2 - margin)
    max_y_offset = max(0.0, cy * zoom - h / 2 - margin)

    # Calculate and clamp offsets to prevent out-of-bounds issues
    try:
      if abs(kep[2]) > 1e-6:
        x_offset = np.clip((kep[0] / kep[2] - cx) * zoom, -max_x_offset, max_x_offset)
        y_offset = np.clip((kep[1] / kep[2] - cy) * zoom, -max_y_offset, max_y_offset)
      else:
        x_offset, y_offset = 0, 0
    except (ZeroDivisionError, OverflowError):
      x_offset, y_offset = 0, 0

    # Cache the computed transformation matrix to avoid recalculations
    self._matrix_cache_key = cache_key
    self._cached_matrix = np.array([
      [zoom * 2 * cx / w, 0, -x_offset / w * 2],
      [0, zoom * 2 * cy / h, -y_offset / h * 2],
      [0, 0, 1.0]
    ])

    video_transform = np.array([
      [zoom, 0.0, (w / 2 + x - x_offset) - (cx * zoom)],
      [0.0, zoom, (h / 2 + y - y_offset) - (cy * zoom)],
      [0.0, 0.0, 1.0]
    ])
    self.model_renderer.set_transform(video_transform @ calib_transform)

    return self._cached_matrix

  def show_event(self):
    if gui_app.sunnypilot_ui():
      ui_state.reset_onroad_sleep_timer(OnroadTimerStatus.RESUME)

  def hide_event(self):
    if gui_app.sunnypilot_ui():
      ui_state.reset_onroad_sleep_timer(OnroadTimerStatus.PAUSE)


if __name__ == "__main__":
  gui_app.init_window("OnRoad Camera View")
  road_camera_view = AugmentedRoadView(NARROW_ROAD_CAM)
  gui_app.push_widget(road_camera_view)
  print("***press space to switch camera view***")
  try:
    for _ in gui_app.render():
      ui_state.update()
      if rl.is_key_released(rl.KeyboardKey.KEY_SPACE):
        if WIDE_CAM in road_camera_view.available_streams:
          stream = NARROW_ROAD_CAM if road_camera_view.stream_type == WIDE_CAM else WIDE_CAM
          road_camera_view.switch_stream(stream)
  finally:
    road_camera_view.close()
