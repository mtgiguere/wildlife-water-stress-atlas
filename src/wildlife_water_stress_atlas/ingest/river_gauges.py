"""
river_gauges.py

What river gauges say about which rivers stop flowing. GIRES predicts it for every river,
but on African gauges it was not trained on it was right only about 70% of the time, mostly
by calling flowing rivers dry. A measurement beats the prediction on its own stretch.

A gauge also speaks for the same river up and down stream until the catchment has changed
by half. Hiding each of 42 gauges in turn, the neighbour was right for 34 and the
prediction for 29. Further than that the neighbour was barely better.
"""

import geopandas as gpd
import numpy as np
import pandas as pd

MIN_YEARS = 8
MIN_DAYS = 25  # measured days for a month to count
NO_FLOW_M3S = 0.001
MAX_CATCHMENT_RATIO = 1.5
MAX_PLACING_M = 3000
MAX_AREA_RATIO = 1.2


def measured_months(monthly: pd.DataFrame) -> pd.DataFrame:
    """The months with enough measured days, with year and month columns."""
    usable = monthly[(monthly["n.available"] >= MIN_DAYS) & monthly["MIN7"].notna()]
    return usable.assign(year=usable["date"].str[:4].astype(int), month=usable["date"].str[5:7].astype(int))


def runs_dry(monthly: pd.DataFrame) -> bool | None:
    """
    Whether a river has, on average, at least one month a year with a week of no flow.

    Agrees with GIRES' own measure (30+ dry days a year) at 72 of the 73 gauges in both.

    Args:
        monthly : GSIM monthly rows: date, MIN7 (lowest 7-day flow, m3/s), n.available (days).

    Returns:
        None if any calendar month was measured in fewer than MIN_YEARS years.
    """
    months = measured_months(monthly)
    by_month = (months["MIN7"] <= NO_FLOW_M3S).groupby(months["month"])
    if by_month.ngroups < 12 or by_month.size().min() < MIN_YEARS:
        return None
    return bool(by_month.mean().sum() >= 1)


def place_gauges(gauges: gpd.GeoDataFrame, rivers: gpd.GeoDataFrame) -> pd.Series:
    """
    The HYRIV_ID each gauge is on: within 3 km, the river whose catchment is closest to the
    gauge's reported one (area, km2). Gauges with no river within 20% are left out.
    """
    # Reproject only the rivers near a gauge: there are hundreds of thousands. 0.1 degrees is over 8 km here.
    near = rivers.sindex.query(gauges.to_crs(rivers.crs).geometry.to_numpy(), predicate="dwithin", distance=0.1)[1]
    gauges, rivers = gauges.to_crs(epsg=6933), rivers.iloc[np.unique(near)].to_crs(epsg=6933)
    gauge, river = rivers.sindex.query(gauges.geometry.to_numpy(), predicate="dwithin", distance=MAX_PLACING_M)
    area = pd.to_numeric(gauges["area"], errors="coerce").to_numpy(dtype=float)[gauge]
    upland = rivers["UPLAND_SKM"].to_numpy(dtype=float)[river]
    with np.errstate(divide="ignore", invalid="ignore"):
        mismatch = np.abs(np.log(upland / area))
    pairs = pd.DataFrame({"gauge": gauges.index[gauge], "HYRIV_ID": rivers["HYRIV_ID"].to_numpy()[river].astype("int64"), "mismatch": mismatch})
    pairs = pairs[pairs["mismatch"] <= np.log(MAX_AREA_RATIO)]
    return pairs.sort_values("mismatch", kind="stable").drop_duplicates("gauge").set_index("gauge")["HYRIV_ID"]


def river_verdicts(gauges: pd.DataFrame, network: pd.DataFrame) -> pd.Series:
    """
    Whether each river a gauge can speak for runs dry, indexed by HYRIV_ID.

    Args:
        gauges  : HYRIV_ID, runs_dry. One row per river.
        network : HYRIV_ID, NEXT_DOWN (0 at the sea), UPLAND_SKM. Every river, unclipped.

    Raises:
        ValueError: if a gauge is on a river the network does not have.
    """
    upland = pd.Series(network["UPLAND_SKM"].to_numpy(dtype=float), index=network["HYRIV_ID"].astype("int64"))
    unknown = set(gauges["HYRIV_ID"]) - set(upland.index)
    if unknown:
        raise ValueError(f"gauges on rivers the network does not have: {sorted(unknown)[:5]}")

    links = network[network["NEXT_DOWN"] > 0].astype({"HYRIV_ID": "int64", "NEXT_DOWN": "int64"})
    down = dict(zip(links["HYRIV_ID"], links["NEXT_DOWN"], strict=True))
    main = links.sort_values("UPLAND_SKM", kind="stable").drop_duplicates("NEXT_DOWN", keep="last")
    main_up = dict(zip(main["NEXT_DOWN"], main["HYRIV_ID"], strict=True))  # the bigger branch: the river itself
    area = upland.to_dict()

    best = {}  # river -> (how different its catchment is from the gauge's, verdict)
    for gauge, dry in zip(gauges["HYRIV_ID"], gauges["runs_dry"], strict=True):
        best[gauge] = (-1.0, dry)
        for step in (down, main_up):
            river = step.get(gauge)
            while river is not None:
                ratio = max(area[river], area[gauge]) / max(min(area[river], area[gauge]), 1e-9)
                if ratio > MAX_CATCHMENT_RATIO:
                    break
                if river not in best or ratio < best[river][0]:
                    best[river] = (ratio, dry)
                river = step.get(river)
    return pd.Series({river: bool(dry) for river, (_, dry) in best.items()}, dtype=bool)
