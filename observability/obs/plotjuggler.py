"""PlotJuggler 4.1 layout for the exported CSVs (structure mirrored from the upstream release-4.1 fixture
pj_app/tests/fixtures/layouts/release-4.1/generic.pj4.xml, PlotJuggler 1b8fb491, MPL-2.0).

STATUS: the XML structure follows the real 4.1 fixture, but the mapping of a CSV column to a curve's ``topic``/``field``
could not be checked without running PlotJuggler (no GUI here; the 4.1 CSV loader lives outside the sparse checkout).
If the layout does not bind, open the CSVs directly (Data > Load, time column ``t_s``) and drag the columns: the CSVs
are fully numeric with time first, the same shape as upstream's own tests/wasm/fixtures/signals/data.csv.
"""
from __future__ import annotations

import uuid
from xml.sax.saxutils import quoteattr

PLOTS = [
    ("Altitude above home (m)", [("positions", "up_m"), ("tracking", "target_up_m")]),
    ("Position north/east (m)", [("positions", "north_m"), ("positions", "east_m"),
                                 ("tracking", "target_north_m"), ("tracking", "target_east_m")]),
    ("Navigation error (m)", [("tracking", "dist_h_to_target_m"), ("tracking", "cross_track_m")]),
    ("Armed / flying / mode", [("status", "armed"), ("status", "flying"), ("status", "mode")]),
    ("Events (command codes) and derived speed", [("events", "event_code"), ("derived_speed", "speed_h_derived_mps")]),
]
COLORS = ["#1f77b4", "#d62728", "#1ac938", "#ff7f0e", "#9467bd", "#17becf"]


def _id(*parts):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "tfg-obs-pj|" + "|".join(parts)))


def layout(title: str = "TFG mission telemetry") -> str:
    tabs = []
    for name, curves in PLOTS:
        lines = [f'              <curve color="{COLORS[i % len(COLORS)]}" field="value" '
                 f'topic={quoteattr(f"{src}/{col}")} visible="true"/>' for i, (src, col) in enumerate(curves)]
        tabs.append(
            f'    <Tab containers="1" id="{_id(title, name)}" tab_name={quoteattr(name)}>\n'
            f'      <Container>\n        <DockSplitter count="1" orientation="-" sizes="1.00000000">\n'
            f'          <DockArea id="{_id(title, name, "area")}" name={quoteattr(name)}>\n'
            f'            <plot id="{_id(title, name, "plot")}" line_width="1.0" mode="TimeSeries" style="LinesAndDots" '
            f'title={quoteattr(name)} tracker_enabled="true">\n' + "\n".join(lines) + "\n"
            f'            </plot>\n          </DockArea>\n        </DockSplitter>\n      </Container>\n    </Tab>')
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<root binding="generic" format="PlotJuggler" pj4_version="4">\n'
            '  <tabbed_widget id="" name="main" parent="main_window">\n' + "\n".join(tabs) + "\n"
            '    <currentTabIndex index="0"/>\n  </tabbed_widget>\n</root>\n')
