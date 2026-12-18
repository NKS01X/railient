"""Every file in tests/fixtures/ntes/ is parsed and checked.

Files named SYNTHETIC_* are hand-made from the documented field names so the
tests run today. Real captures (scripts/capture_ntes_samples.py) are checked
with the same invariants; add an "expected" block to pin exact values.
"""
import glob
import json
import os

import pytest

from backend.providers.ntes_parse import parse_exceptions, parse_live_status, parse_station_board

FILES = sorted(glob.glob(os.path.join(os.path.dirname(__file__), "fixtures", "ntes", "*.json")))


@pytest.mark.parametrize("path", FILES, ids=[os.path.basename(p) for p in FILES])
def test_fixture(path):
    fx = json.load(open(path, encoding="utf-8"))
    kind, t, exp = fx["kind"], fx["fetched_at"], fx.get("expected") or {}
    assert 10**9 < t < 10**10, "fetched_at must be epoch SECONDS"
    if kind == "station_live":
        b = parse_station_board(fx.get("response"), fx["args"]["station_code"], t, error=fx.get("error"))
        if fx.get("error"):
            assert not b.ok
            return
        assert b.ok
        for o in b.observations:
            assert o.train_no.isdigit() and len(o.train_no) == 5
            for ts in (o.sched_arr, o.sched_dep, o.eta, o.etd):
                assert ts is None or abs(ts - t) < 36 * 3600, "time parsed to the wrong day"
            for d in (o.delay_arr_min, o.delay_dep_min):
                assert d is None or -120 <= d <= 720
            assert o.observed_at == t
        byno = {o.train_no: o for o in b.observations}
        for no, fields in exp.items():
            for k, v in fields.items():
                assert getattr(byno[no], k) == v, (no, k)
    elif kind == "live_status":
        o = parse_live_status(fx.get("response"), fx["args"]["station_code"], t)
        for k, v in exp.items():
            assert getattr(o, k) == v, k
    elif kind == "exceptions":
        r = parse_exceptions(fx["args"]["train_no"], t, response=fx.get("response"), error_message=fx.get("error"))
        if "ok" in exp:
            assert r.ok == exp["ok"]
        for d, v in exp.get("cancelled_on", {}).items():
            assert r.cancelled_on(d) == v, d
    else:
        pytest.fail(f"unknown fixture kind {kind}")
