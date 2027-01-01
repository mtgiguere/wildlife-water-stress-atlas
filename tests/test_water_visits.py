"""Do tracked animals reach the water on our map? analytics/water_visits.py"""

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import Point, box

from wildlife_water_stress_atlas.analytics.water_visits import chance_visit_share, visit_share

UTM = "EPSG:32733"


def _track(animal="A", days=6, visits=(), step_hours=1):
    """Hourly positions 20 km from the origin, except one hour at it on each visit day."""
    times = pd.date_range("2020-07-01", periods=24 * days // step_hours, freq=f"{step_hours}h")
    day = (times - times[0]).days
    points = [Point(0, 0) if d in visits and t.hour == 12 else Point(20_000, 0) for t, d in zip(times, day, strict=True)]
    return gpd.GeoDataFrame({"animal": animal, "time": times}, geometry=points, crs=UTM)


def _water(*shapes):
    return gpd.GeoSeries(shapes, crs=UTM)


def test_share_of_periods_with_a_visit():
    """Six days are two 3-day periods; only the first includes a visit."""
    assert visit_share(_track(visits=[1]), _water(Point(500, 0)), radius_m=1_000).to_dict() == {"A": 0.5}
    assert visit_share(_track(visits=[1, 4]), _water(Point(500, 0)), radius_m=1_000).to_dict() == {"A": 1.0}


def test_near_is_not_a_visit_and_standing_in_water_is():
    assert visit_share(_track(visits=[1]), _water(Point(1_500, 0)), radius_m=1_000)["A"] == 0
    assert visit_share(_track(), _water(box(19_000, -1_000, 21_000, 1_000)), radius_m=1_000)["A"] == 1


def test_each_animal_counts_separately():
    tracks = pd.concat([_track("A", visits=[1, 4]), _track("B")], ignore_index=True)
    assert visit_share(tracks, _water(Point(0, 0)), radius_m=1_000).to_dict() == {"A": 1.0, "B": 0.0}


def test_periods_with_too_few_positions_are_not_judged():
    """A collar that reports rarely would miss visits, which is not the same as no visit."""
    assert visit_share(_track(step_hours=6), _water(Point(0, 0)), radius_m=1_000).empty


def test_no_water_means_no_visits():
    assert visit_share(_track(visits=[1]), _water(), radius_m=1_000)["A"] == 0


def test_chance_is_low_for_one_waterhole_and_high_for_water_everywhere():
    track = _track(visits=[1, 4])
    assert chance_visit_share(track, _water(Point(0, 0)), radius_m=1_000)["A"] == 0
    assert chance_visit_share(track, _water(box(-1e5, -1e5, 1e5, 1e5)), radius_m=1_000)["A"] == 1


def test_degrees_are_refused():
    with pytest.raises(ValueError, match="metres"):
        visit_share(_track().to_crs(4326), _water(Point(0, 0)).to_crs(4326), radius_m=1_000)
