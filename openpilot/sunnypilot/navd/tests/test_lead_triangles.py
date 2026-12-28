"""Two lead triangles on screen: leadTwo is often the same car as leadOne and must not be drawn again."""
from types import SimpleNamespace as NS

import numpy as np

from openpilot.selfdrive.ui.onroad import model_renderer as mr


def lead(present=True, d=30.0, y=0.0):
  return NS(present=present, dRel=d, yRel=y, vRel=0.0)


def test_the_same_car_twice_is_one_triangle_and_a_different_car_is_two():
  assert mr.is_duplicate_lead(lead(d=30.0), lead(d=31.5, y=0.4))  # same car, a second track
  assert not mr.is_duplicate_lead(lead(d=30.0), lead(d=45.0))  # a car further ahead
  assert not mr.is_duplicate_lead(lead(d=30.0, y=0.0), lead(d=30.5, y=3.4))  # same distance, next lane
  assert not mr.is_duplicate_lead(lead(present=False), lead())  # no lead one: lead two is the only one, draw it
  assert not mr.is_duplicate_lead(lead(), lead(present=False))
  assert not mr.is_duplicate_lead(None, lead())


def test_update_leads_skips_the_duplicate():
  r = mr.ModelRenderer.__new__(mr.ModelRenderer)
  seen = []
  r._get_path_length_idx = lambda arr, d: 0
  r._path = NS(raw_points=np.zeros((4, 3)))
  r._camera_offset = r._path_offset_z = 0.0
  r._rect = None
  r._map_to_screen = lambda d, y, z: (d, y)
  r._update_lead_vehicle = lambda d, v, point, rect: seen.append(d) or NS(glow=[1], chevron=[1])
  radar = NS(leadOne=lead(d=30.0), leadTwo=lead(d=31.0, y=0.2))
  r._update_leads(radar, [0.0])
  assert seen == [30.0]
  radar2 = NS(leadOne=lead(d=30.0), leadTwo=lead(d=60.0))
  seen.clear()
  r._update_leads(radar2, [0.0])
  assert seen == [30.0, 60.0]
