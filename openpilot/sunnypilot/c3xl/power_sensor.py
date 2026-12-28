"""snjvirtual/sunnypilot: the C3XL's power sensor (INA231) reports a mis-scaled power register: 136 W while the same chip's voltage
(5.12 V) and current (0.299 A) multiply to 1.5 W, which matches the SOM's own estimate. Use volts x amps when the register is implausible."""

MAX_PLAUSIBLE_W = 60.0  # a comma 3X draws 10-25 W in total


def sane_power_draw(register_uw: float, in_mv: float, curr_ma: float) -> float:
  """Watts. The power register (microwatts) if plausible, else voltage (mV) x current (mA); 0 if neither is."""
  register_w = register_uw / 1e6
  if 0 <= register_w <= MAX_PLAUSIBLE_W:
    return register_w
  volts_amps = (in_mv / 1e3) * (curr_ma / 1e3)
  return volts_amps if 0 <= volts_amps <= MAX_PLAUSIBLE_W else 0.0
