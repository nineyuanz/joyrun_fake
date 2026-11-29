"""geo_math 纯函数单测：距离、方位角、线段关系、点在多边形内。"""

import math

import pytest

from joyrun_fake.geo_math import (
    bearing_rad,
    haversine_m,
    percentiles,
    point_in_poly,
    seg_dist,
    seg_intersection,
)


def test_haversine_one_degree_lat():
    d = haversine_m((0.0, 0.0), (1.0, 0.0))
    assert abs(d - 111195) < 500


def test_bearing_cardinal():
    assert abs(bearing_rad((0.0, 0.0), (1.0, 0.0))) < 1e-9
    assert abs(bearing_rad((0.0, 0.0), (0.0, 1.0)) - math.pi / 2) < 1e-6


def test_point_in_poly():
    square = [(0, 0), (0, 2), (2, 2), (2, 0)]
    assert point_in_poly((1, 1), square)
    assert not point_in_poly((3, 1), square)


def test_seg_intersection():
    hit = seg_intersection((0, 0), (2, 2), (0, 2), (2, 0))
    assert hit is not None
    assert abs(hit[0] - 1) < 1e-9 and abs(hit[1] - 1) < 1e-9

    assert seg_intersection((0, 0), (1, 1), (2, 2), (3, 3)) is None


def test_seg_dist():
    assert abs(seg_dist((1, 1), (0, 0), (2, 0)) - 1) < 1e-9


def test_percentiles():
    vals = list(range(101))
    p50 = percentiles(vals, [0.5])[0]
    assert 49 <= p50 <= 51


@pytest.mark.parametrize("bad", [None, []])
def test_percentiles_empty(bad):
    assert percentiles(bad or [], [0.5]) == [0.0]
