from openpilot.sunnypilot.c3xl.power_sensor import MAX_PLAUSIBLE_W, sane_power_draw


def test_the_value_seen_on_the_device_is_replaced_by_volts_times_amps():
  w = sane_power_draw(135_985_125, 5120, 299)  # what the C3XL's chip reported: 136 W, 5.12 V, 299 mA
  assert abs(w - 1.53) < 0.01


def test_a_plausible_register_is_kept_and_nonsense_gives_zero():
  assert sane_power_draw(14_500_000, 12_000, 1_200) == 14.5
  assert sane_power_draw(135_985_125, 90_000, 5_000) == 0.0  # both implausible
  assert sane_power_draw(-5, 5120, 299) == sane_power_draw(135_985_125, 5120, 299)  # a negative register is not trusted either
  assert MAX_PLAUSIBLE_W == 60.0


def test_hardware_uses_it():
  from pathlib import Path
  src = (Path(__file__).resolve().parents[4] / "openpilot/common/hardware/comma/hardware.py").read_text()
  assert "sane_power_draw" in src and src.count("power1_input") == 1
