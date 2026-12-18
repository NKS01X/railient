"""Statistics, propagation and transfer: the maths underneath everything."""
import math
import random

import pytest

from backend.core.config import EngineConfig
from backend.core.models import DataTrust, DelayPrior, Mobility
from backend.core.propagation import _solve_damped, project_leg1, project_leg2
from backend.core.stats import LogNormal, SplitNormal, mad_sd, phi, theil_sen
from backend.core.transfer import StationProfile, StationRegistry, TransferModel
from tests.helpers import M, T0, hist


# ------------------------------------------------------------------ stats
@pytest.mark.parametrize("m,sl,sr", [(0, 1, 1), (10, 3, 6), (-2, 5, 2)])
def test_split_normal_cdf_ppf_inverse(m, sl, sr):
    d = SplitNormal(m, sl, sr)
    for u in (0.01, 0.1, 0.3, 0.5, 0.7, 0.9, 0.99):
        assert d.cdf(d.ppf(u)) == pytest.approx(u, abs=1e-9)
    assert d.cdf(m) == pytest.approx(sl / (sl + sr))


def test_split_normal_symmetric_equals_normal():
    d = SplitNormal(5, 2, 2)
    for x in (-1, 3, 5, 8):
        assert d.cdf(x) == pytest.approx(phi((x - 5) / 2), abs=1e-12)


def test_split_normal_truncation_respects_bound():
    d = SplitNormal.from_sigma(0, 10, 1.6, lo=7.0)
    xs = [d.ppf((i + 0.5) / 500) for i in range(500)]
    assert min(xs) >= 7.0
    assert d.cdf(7.0) == pytest.approx(0.0, abs=1e-12)
    assert d.cdf(d.ppf(0.5)) == pytest.approx(0.5, abs=1e-9)


def test_split_normal_mean_matches_sampling():
    d = SplitNormal(10, 2, 5)
    xs = [d.ppf((i + 0.5) / 20000) for i in range(20000)]
    assert sum(xs) / len(xs) == pytest.approx(d.untruncated_mean(), abs=0.05)


def test_lognormal_quantiles():
    t = LogNormal(10, 0.3)
    assert t.ppf(0.5) == pytest.approx(10)
    assert t.cdf(10) == pytest.approx(0.5)
    assert t.ppf(0.9) == pytest.approx(10 * math.exp(0.3 * 1.2815515655), rel=1e-6)


def test_theil_sen_ignores_one_outlier():
    pts = [(0, 0), (1, 1), (2, 2), (3, 3), (4, 100), (5, 5)]
    b, a = theil_sen(pts)
    assert b == pytest.approx(1.0)
    assert a == pytest.approx(0.0)


def test_mad_sd_close_to_sd_for_normal_data():
    rng = random.Random(1)
    xs = [rng.gauss(0, 3) for _ in range(5000)]
    assert mad_sd(xs) == pytest.approx(3, rel=0.06)


# ------------------------------------------------------------------ propagation
SCHED = T0 + 120 * M   # leg-1 scheduled arrival: 2 h after T0


def test_damped_fixed_point_satisfies_equation():
    d0, v, tau = 10.0, 0.5, 60.0
    d, h = _solve_damped(d0, v, SCHED, T0, tau)
    assert d == pytest.approx(d0 + v * tau * (1 - math.exp(-h / tau)), abs=1e-6)
    assert h == pytest.approx(120 + d, abs=1e-6)


def test_steady_creep_detected_and_projected_beyond_latest():
    h = hist("1", [(-25, 5), (-20, 6.5), (-15, 8), (-10, 9.5), (-5, 11), (0, 12.5)])
    p = project_leg1(h, "1", SCHED, T0)
    assert p.trend == pytest.approx(0.3, abs=1e-6)
    assert p.mode > 12.5 + 10                         # keeps growing until arrival
    assert p.mode < 12.5 + 0.3 * 60 + 1e-6            # but damped (<= v * tau)


def test_jittery_data_has_almost_no_trend():
    h = hist("1", [(-25, 12), (-20, 17), (-15, 11), (-10, 18), (-5, 12), (0, 17)])
    p = project_leg1(h, "1", SCHED, T0)
    assert abs(p.trend) < 0.05
    assert p.resid_sd > 2                              # jitter becomes uncertainty instead
    assert 12 < p.mode < 17


def test_leg1_upward_jump_believed_immediately_downward_not():
    up = project_leg1(hist("1", [(-20, 10), (-15, 10), (-10, 10), (-5, 10), (0, 40)]), "1", SCHED, T0)
    assert up.mode >= 40
    down = project_leg1(hist("1", [(-20, 40), (-15, 40), (-10, 40), (-5, 40), (0, 10)]), "1", SCHED, T0)
    assert down.mode >= 39                              # one low reading isn't trusted yet


def test_leg2_never_later_than_latest_and_upward_jump_needs_confirmation():
    sched2 = T0 + 150 * M
    p = project_leg2(hist("2", [(-20, 0), (-15, 0), (-10, 0), (-5, 0), (0, 25)]), "2", sched2, T0)
    assert p.mode < 5                                    # one late reading isn't banked yet
    p2 = project_leg2(hist("2", [(-10, 0), (-5, 25), (0, 25)]), "2", sched2, T0)
    assert p2.mode <= 25
    assert all(p2.sample(u) >= 0 for u in (0.001, 0.2, 0.5))


def test_leg2_without_data_assumed_on_time():
    p = project_leg2(None, "2", T0 + 60 * M, T0)
    assert p.fixed_delay == 0.0 and p.sample(0.99) == 0.0


def test_leg2_credit_decays_when_stale():
    sched2 = T0 + 200 * M
    pts = [(-30, 40), (-25, 40), (-20, 40)]
    fresh = project_leg2(hist("2", pts), "2", sched2, T0 + -20 * M + 5 * M)
    stale = project_leg2(hist("2", pts), "2", sched2, T0 + 60 * M)
    assert fresh.mode == pytest.approx(40, abs=0.5)
    assert stale.mode < 20


def test_uncertainty_grows_with_staleness():
    pts = [(-20, 10), (-15, 10), (-10, 10), (-5, 10), (0, 10)]
    sig = [project_leg1(hist("1", pts), "1", SCHED, T0 + a * M).sigma for a in (0, 10, 20, 40, 60)]
    assert all(b > a for a, b in zip(sig, sig[1:]))
    trusts = [project_leg1(hist("1", pts), "1", SCHED, T0 + a * M).trust for a in (0, 20, 40)]
    assert trusts == [DataTrust.FRESH, DataTrust.AGING, DataTrust.STALE]


def test_not_arrived_reading_is_a_hard_lower_bound():
    # Reading at T0+130 (10 min after scheduled arrival) says "not arrived, 5 late" (stale ETA).
    h = hist("1", [(130, 5)], has_arrived=False)
    p = project_leg1(h, "1", SCHED, T0 + 131 * M)
    assert min(p.sample((i + 0.5) / 200) for i in range(200)) >= 10 - 1e-9
    # ...but only when the provider explicitly said so: unknown is not "not arrived"
    p_unknown = project_leg1(hist("1", [(130, 5)]), "1", SCHED, T0 + 131 * M)
    assert min(p_unknown.sample((i + 0.5) / 200) for i in range(200)) < 10


def test_arrived_train_is_certain():
    h = hist("1", [(118, 3)], has_arrived=True, actual_arr=SCHED + 4 * M)
    p = project_leg1(h, "1", SCHED, T0 + 125 * M)
    assert p.confirmed and p.fixed_delay == pytest.approx(4)


def test_prior_used_before_board_window_and_not_called_stale():
    far = T0 + 10 * 60 * M     # 10 h away: board (4 h window) can't list it yet
    p = project_leg1(None, "1", far, T0, DelayPrior(20, 30))
    assert p.trust == DataTrust.PRIOR and p.mode == 20


# ------------------------------------------------------------------ transfer
def _tm():
    reg = StationRegistry({"HWH": StationProfile(code="HWH", tier="NSG1", n_platforms=23,
                                                 complexes=[[str(i) for i in range(1, 16)],
                                                            [str(i) for i in range(16, 24)]],
                                                 inter_complex_min=6, walk_matrix={"1|16": 14.0}),
                           "XYZ": StationProfile(code="XYZ", tier="NSG5", has_lift=False)})
    return TransferModel(reg)


def test_transfer_known_vs_unknown_and_matrix():
    tm = _tm()
    _, near = tm.estimate("HWH", "8", "9", Mobility.SOLO)
    _, unk = tm.estimate("HWH", None, None, Mobility.SOLO)
    _, mat = tm.estimate("HWH", "16", "1", Mobility.SOLO)
    assert unk.median_min > near.median_min           # unknown platform penalised
    assert unk.log_sd > near.log_sd
    assert mat.walk_min == 14.0                       # measured walk used, symmetric key
    _, cross = tm.estimate("HWH", "15", "17", Mobility.SOLO)
    assert cross.walk_min > tm.estimate("HWH", "13", "15", Mobility.SOLO)[1].walk_min + 5


def test_transfer_mobility_order_and_no_lift():
    tm = _tm()
    meds = [tm.estimate("HWH", "2", "5", m)[1].median_min for m in
            (Mobility.SOLO, Mobility.LUGGAGE, Mobility.FAMILY, Mobility.ELDERLY, Mobility.WHEELCHAIR)]
    assert meds == sorted(meds)
    wc_lift = tm.estimate("HWH", "2", "5", Mobility.WHEELCHAIR)[1]
    wc_nolift = tm.estimate("XYZ", "1", "2", Mobility.WHEELCHAIR)[1]
    assert wc_nolift.mobility_factor > wc_lift.mobility_factor


def test_unknown_station_falls_back_to_default_tier():
    _, est = TransferModel().estimate("NEWSTN", "1", "3", "solo")
    assert est.median_min > 0


def test_two_readings_comfortable_change_waits_for_confirmation():
    assert project_leg1(hist("1", [(-5, 30), (0, 10)]), "1", SCHED, T0).mode >= 30
    assert project_leg2(hist("2", [(-5, 0), (0, 30)]), "2", T0 + 200 * M, T0).mode == 0
