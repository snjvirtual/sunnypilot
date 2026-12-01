"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import subprocess

from openpilot.common.basedir import BASEDIR

from openpilot.selfdrive.ui.layouts.settings.software import SoftwareLayout
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.multilang import tr, tr_noop
from openpilot.system.ui.widgets import DialogResult
from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog

from openpilot.system.ui.sunnypilot.widgets.list_view import toggle_item_sp
from openpilot.system.ui.widgets.list_view import button_item
from openpilot.system.ui.sunnypilot.widgets.tree_dialog import TreeOptionDialog, TreeNode, TreeFolder


DESCRIPTIONS = {
  'disable_updates_offroad': tr_noop(
    "When enabled, automatic software updates will be off.<br><b>This requires a reboot to take effect.</b>"
  ),
  'disable_updates_onroad': tr_noop(
    "Please enable \"Always Offroad\" mode or turn off the vehicle to adjust these toggles."
  )
}


# snjvirtual/sp: forks the device can update from (Settings > Software > Fork). The branch list comes from the selected
# fork itself (updated publishes UpdaterAvailableBranches after a check); these defaults show until then.
FORKS = {
  "snjvirtual/sunnypilot": ("https://github.com/snjvirtual/sunnypilot.git", ("c3xl-dev-vision", "c3xl-dev")),
  "Mr-One": ("https://jihulab.com/mr-one/openpilot.git", ("c3xl-dev", "3xl")),
}
HIDDEN_BRANCHES = ("main", "master")
HIDDEN_BRANCH_PREFIXES = ("mrone/", "backup/", "codex/")


def current_fork() -> str:
  try:
    url = subprocess.run(["git", "-C", BASEDIR, "remote", "get-url", "origin"], capture_output=True, text=True,
                         timeout=5).stdout.strip()
  except (OSError, subprocess.SubprocessError):
    return ""
  norm = url.rstrip("/").removesuffix(".git").lower()
  for name, (fork_url, _) in FORKS.items():
    if norm == fork_url.removesuffix(".git").lower():
      return name
  return url


def available_branches(fork: str) -> list[str]:
  published = [b for b in (ui_state.params.get("UpdaterAvailableBranches") or "").split(",") if b]
  branches = [b for b in published if b not in HIDDEN_BRANCHES and not b.startswith(HIDDEN_BRANCH_PREFIXES)]
  return sorted(branches) or list(FORKS.get(fork, ("", ()))[1])


class SoftwareLayoutSP(SoftwareLayout):
  def __init__(self):
    super().__init__()
    self.disable_updates_toggle = toggle_item_sp(
      lambda: tr("Disable Updates"),
      description="",
      initial_state=ui_state.params.get_bool("DisableUpdates"),
      callback=self._on_disable_updates_toggled,
    )
    self._fork_dialog = None
    self._fork_btn = button_item(lambda: tr("Fork"), lambda: tr("SELECT"), callback=self._on_select_fork)
    self._fork_btn.action_item.set_value(current_fork())
    self._scroller.add_widget(self._fork_btn)
    self._scroller.add_widget(self._branch_btn)
    self._scroller.add_widget(self.disable_updates_toggle)

  def _handle_reboot(self, result):
    if result == DialogResult.CONFIRM:
      ui_state.params.put_bool("DisableUpdates", self.disable_updates_toggle.action_item.get_state())
      ui_state.params.put_bool("DoReboot", True)
    else:
      self.disable_updates_toggle.action_item.set_state(ui_state.params.get_bool("DisableUpdates"))

  def _on_disable_updates_toggled(self, enabled):
    dialog = ConfirmDialog(tr("System reboot required for changes to take effect. Reboot now?"), tr("Reboot"), callback=self._handle_reboot)
    gui_app.push_widget(dialog)

  def _on_select_fork(self):
    current = current_fork()
    nodes = [TreeNode(name, {'display_name': name}) for name in FORKS]

    def _on_fork_selected(result):
      if result == DialogResult.CONFIRM and self._fork_dialog is not None:
        name = self._fork_dialog.selection_ref
        if name in FORKS and name != current:
          url, defaults = FORKS[name]
          ok = subprocess.run(["git", "-C", BASEDIR, "remote", "set-url", "origin", url], check=False).returncode == 0
          if ok:
            ui_state.params.put("UpdaterAvailableBranches", ",".join(defaults))
            ui_state.params.put("UpdaterTargetBranch", defaults[0])
            self._branch_btn.action_item.set_value(defaults[0])
            self._fork_btn.action_item.set_value(name)
            subprocess.run(["pkill", "-SIGUSR1", "-f", "openpilot.system.updated.updated"], check=False)
      self._fork_dialog = None

    self._fork_dialog = TreeOptionDialog(tr("Select a fork"), [TreeFolder("", nodes)], current if current in FORKS else "",
                                         "", on_exit=_on_fork_selected)
    gui_app.push_widget(self._fork_dialog)

  def _on_select_branch(self):
    branches = available_branches(current_fork())
    current_target = ui_state.params.get("UpdaterTargetBranch") or ""
    if current_target not in branches:
      current_target = ""

    top_level_nodes = [TreeNode(branch, {'display_name': branch}) for branch in branches]
    folders = [TreeFolder("", top_level_nodes)]

    def _on_branch_selected(result):
      if result == DialogResult.CONFIRM and self._branch_dialog is not None:
        selection = self._branch_dialog.selection_ref
        if selection:
          ui_state.params.put("UpdaterTargetBranch", selection)
          self._branch_btn.action_item.set_value(selection)
          subprocess.run(["pkill", "-SIGUSR1", "-f", "openpilot.system.updated.updated"], check=False)
      self._branch_dialog = None

    self._branch_dialog = TreeOptionDialog(tr("Select a branch"), folders, current_target, "",
                                           on_exit=_on_branch_selected)

    gui_app.push_widget(self._branch_dialog)

  def _update_state(self):
    super()._update_state()
    self._branch_btn.set_visible(True)  # snjvirtual/sp: Mr-One hid it (2ccacd2)
    self._fork_btn.action_item.set_enabled(ui_state.is_offroad())
    self._branch_btn.action_item.set_enabled(ui_state.is_offroad())
    show_advanced = ui_state.params.get_bool("ShowAdvancedControls")
    self.disable_updates_toggle.action_item.set_enabled(ui_state.is_offroad())
    self.disable_updates_toggle.set_visible(show_advanced)

    disable_updates_desc = tr(DESCRIPTIONS["disable_updates_offroad"] if ui_state.is_offroad() else DESCRIPTIONS["disable_updates_onroad"])
    self.disable_updates_toggle.set_description(disable_updates_desc)
