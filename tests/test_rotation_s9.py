"""Stage 09 P0: exact-5 starting-lineup mathematics (log domain) and the minutes projection.

Every test runs with numpy floating-point warnings raised as errors: a warning is a failure, never suppressed."""
import itertools

import numpy as np
import pytest

from cbb_platform.prod import rotation_s9 as R


@pytest.fixture(autouse=True)
def _fp_errors():
    with np.errstate(all="raise"):
        yield


def brute(u, mask, k=5):
    idx = np.flatnonzero(mask)
    logs, inc = [], {i: [] for i in idx}
    for S in itertools.combinations(idx, k):
        s = float(np.sum(u[list(S)]))
        logs.append(s)
        for i in S:
            inc[i].append(s)
    lz = np.logaddexp.reduce(logs)
    pi = np.zeros(len(u))
    for i in idx:
        pi[i] = np.exp(np.logaddexp.reduce(inc[i]) - lz) if inc[i] else 0.0
    return lz, pi


def check(pi, mask, k=5):
    assert np.isfinite(pi).all()
    assert (pi >= 0).all() and (pi <= 1 + 1e-12).all()
    assert np.allclose(pi.sum(-1), k, atol=1e-9)
    assert (pi[~mask] == 0).all()


@pytest.mark.parametrize("n", [5, 6, 9, 12, 14])
def test_enumeration_normalizer_and_inclusion(n):
    rng = np.random.default_rng(n)
    u = rng.normal(0, 1.5, n)
    mask = np.ones(n, bool)
    lpi, lek = R.log_inclusion(u[None], mask[None])
    lz, pib = brute(u, mask)
    assert abs(lek[0] - lz) < 1e-10
    assert np.abs(np.exp(lpi[0]) - pib).max() < 1e-10
    check(np.exp(lpi), mask[None])


def test_exactly_five_eligible_all_start():
    u = np.array([3.0, -2.0, 0.1, 7.0, -9.0])
    pi = R.inclusion_probs(u[None], np.ones((1, 5), bool))
    assert np.allclose(pi, 1.0, atol=1e-12)


def test_fewer_than_five_eligible_is_explicit_disposition():
    mask = np.array([[True] * 4 + [False] * 3])
    with pytest.raises(R.InfeasibleTeamState):
        R.inclusion_probs(np.zeros((1, 7)), mask)


@pytest.mark.parametrize("scale", [50.0, 300.0, 700.0, 5000.0])
def test_extreme_utilities_finite_and_exact(scale):
    rng = np.random.default_rng(1)
    u = rng.normal(0, 1, 13) * scale
    mask = np.ones(13, bool)
    lpi, lek = R.log_inclusion(u[None], mask[None])
    assert np.isfinite(lek).all()
    pi = R.exp0(lpi)
    check(pi, mask[None])
    top5 = np.argsort(-u)[:5]
    if scale >= 300:      # separated by >> 1: the top five are (numerically) certain
        assert np.allclose(pi[0, top5], 1.0, atol=1e-9)


def test_all_negative_extreme_utilities_do_not_underflow():
    u = np.full(10, -1000.0) + np.arange(10) * 1e-3
    pi = R.inclusion_probs(u[None], np.ones((1, 10), bool))
    check(pi, np.ones((1, 10), bool))


def test_tied_utilities_uniform():
    pi = R.inclusion_probs(np.zeros((1, 11)), np.ones((1, 11), bool))
    assert np.allclose(pi, 5 / 11, atol=1e-12)


def test_confirmed_unavailable_excluded_even_with_large_utility():
    u = np.array([[100.0, 0, 0, 0, 0, 0, 0]])
    mask = np.array([[False, True, True, True, True, True, True]])
    pi = R.inclusion_probs(u, mask)
    assert pi[0, 0] == 0.0
    assert np.allclose(pi[0, 1:], 5 / 6)


def test_missing_feature_on_eligible_candidate_raises():
    u = np.array([[0.0, np.nan, 0, 0, 0, 0]])
    with pytest.raises(ValueError):
        R.inclusion_probs(u, np.ones((1, 6), bool))
    # the same NaN on an ineligible (masked) slot is ignored
    m = np.ones((1, 6), bool); m[0, 1] = False
    with pytest.raises(R.InfeasibleTeamState):           # 5 eligible left -> fine; 4 eligible -> infeasible
        R.inclusion_probs(np.where(m, 0.0, np.nan)[:, :5], m[:, :5])
    assert np.allclose(R.inclusion_probs(np.where(m, 0.0, np.nan), m)[0, m[0]], 1.0)


def test_near_deterministic():
    u = np.array([[30.0, 30, 30, 30, 30, -30, -30, -30]])
    pi = R.inclusion_probs(u, np.ones((1, 8), bool))
    assert np.allclose(pi[0, :5], 1.0, atol=1e-12) and np.all(pi[0, 5:] < 1e-20)


def test_utility_shift_invariance_and_likelihood():
    rng = np.random.default_rng(3)
    X = rng.normal(size=(5, 12, 3)); mask = np.ones((5, 12), bool); mask[4, 9:] = False
    y = np.zeros((5, 12))
    for t in range(5):
        y[t, rng.choice(np.flatnonzero(mask[t]), 5, replace=False)] = 1
    b = rng.normal(size=3)
    f0, g0 = R.cl_negll(b, X, mask, y)
    Xs = X + rng.normal(size=(5, 1, 3)) * 10           # team-constant feature shift = per-team utility shift
    f1, g1 = R.cl_negll(b, Xs, mask, y)
    assert abs(f0 - f1) < 1e-8
    # likelihood equals brute force
    tot = 0.0
    for t in range(5):
        u = X[t] @ b
        lz, _ = brute(u, mask[t])
        tot += u[y[t] > 0].sum() - lz
    assert abs(-f0 - tot) < 1e-9


def test_gradient_central_differences():
    rng = np.random.default_rng(4)
    X = rng.normal(size=(6, 13, 4)); mask = rng.random((6, 13)) < 0.85; mask[:, :6] = True
    y = np.zeros((6, 13))
    for t in range(6):
        y[t, rng.choice(np.flatnonzero(mask[t]), 5, replace=False)] = 1
    b = rng.normal(size=4) * 0.7
    f, g = R.cl_negll(b, X, mask, y, l2=0.3)
    h = 1e-6
    fd = np.array([(R.cl_negll(b + h * e, X, mask, y, l2=0.3)[0] - R.cl_negll(b - h * e, X, mask, y, l2=0.3)[0]) / (2 * h)
                   for e in np.eye(4)])
    assert np.abs(fd - g).max() < 1e-6


def test_sampler_exactly_five_and_matches_inclusion():
    rng = np.random.default_rng(5)
    u = rng.normal(0, 1.2, 12); mask = np.ones(12, bool); mask[[2, 7]] = False
    s = R.cl_sample(u, mask, rng.random((100000, 12)))
    assert (s.sum(1) == 5).all() and not s[:, ~mask].any()
    pi = R.inclusion_probs(u[None], mask[None])[0]
    assert np.abs(s.mean(0) - pi).max() < 0.006


def test_sampler_extreme_utilities():
    u = np.array([800.0, 799, 798, 797, 796, -800, -900, 0.0])
    s = R.cl_sample(u, np.ones(8, bool), np.random.default_rng(6).random((2000, 8)))
    assert (s.sum(1) == 5).all() and s[:, :5].all()


def test_projection_conservation_and_bounds():
    rng = np.random.default_rng(7)
    r = rng.uniform(0, 45, (2000, 11)); act = rng.random((2000, 11)) < 0.8
    act[:, :5] = True
    dur = 40 + 5 * (rng.random(2000) < 0.1)
    m, Rr = R.project(r, rng.uniform(0.5, 2, 11), act, dur, np.full(2000, 2.0), 4.0)
    assert np.abs(m.sum(1) + Rr - 5 * dur).max() < 1e-9
    assert (m >= 0).all() and (m <= dur[:, None] + 1e-12).all() and (m[~act] == 0).all() and (Rr >= 0).all()


# ---------------------------------------------------------------------------- identity-permutation invariance (Phase 2 B2)
def _team_fixture(rng, n_teams=3, n=13):
    key = np.round(rng.gamma(1.0, 40.0, size=n_teams * n), 0)
    key[rng.random(n_teams * n) < 0.45] = 0.0                   # tied block of players without L5 minutes
    key[3] = key[4]                                              # a positive-key tie
    team = np.repeat(np.arange(n_teams), n)
    ids = np.array([f"p{rng.integers(1e9):09d}" for _ in range(n_teams * n)])
    return key, team, ids


def _incumbent_rank(key, team, ids):
    """player_state.py:199-200 semantics: ORDER BY key DESC, canonical_player_id."""
    out = np.empty(len(key))
    for t in np.unique(team):
        ix = np.flatnonzero(team == t)
        o = sorted(ix, key=lambda i: (-key[i], ids[i]))
        out[o] = np.arange(1, len(ix) + 1)
    return out


def test_incumbent_rank_depends_on_player_ids():
    """Documents the defect: re-hashing ids with identical basketball features changes the incumbent rank."""
    rng = np.random.default_rng(7)
    key, team, ids = _team_fixture(rng)
    ids2 = np.array([f"q{rng.integers(1e9):09d}" for _ in ids])
    assert not np.array_equal(_incumbent_rank(key, team, ids), _incumbent_rank(key, team, ids2))


def test_hash_free_rank_invariant_to_ids_and_row_order():
    rng = np.random.default_rng(11)
    key, team, ids = _team_fixture(rng)
    r = R.role_rank_hash_free(key, team)
    for _ in range(25):
        perm = rng.permutation(len(key))
        rp = R.role_rank_hash_free(key[perm], team[perm])
        np.testing.assert_array_equal(rp, r[perm])
    # average rank = expectation of the incumbent rank over random tie orders (same mean input to frozen coefficients)
    acc = np.zeros(len(key))
    for _ in range(4000):
        acc += _incumbent_rank(key, team, np.array([f"{x:012d}" for x in rng.permutation(len(key))]))
    np.testing.assert_allclose(acc / 4000, r, atol=0.2)
    for t in np.unique(team):                                    # ranks of a team sum to n(n+1)/2
        m = team == t
        assert r[m].sum() == m.sum() * (m.sum() + 1) / 2


def test_hash_free_rank_rejects_nonfinite_key():
    with pytest.raises(ValueError):
        R.role_rank_hash_free(np.array([1.0, np.nan]), np.array([0, 0]))


def test_starter_law_invariant_to_row_permutation():
    """Exact-5 inclusion probabilities depend on utilities only: permuting rows / relabelling ids permutes outputs."""
    rng = np.random.default_rng(13)
    u = rng.normal(0, 2, 12)
    mask = np.ones(12, bool)
    pi = R.inclusion_probs(u[None], mask[None])[0]
    for _ in range(10):
        perm = rng.permutation(12)
        np.testing.assert_allclose(R.inclusion_probs(u[perm][None], mask[None])[0], pi[perm], rtol=0, atol=1e-13)


# ---------------------------------------------------------------------------- S9 closure components
def _toy_params(candidate="S9_CORE"):
    cols = ["abs_new", "abs_2_3", "abs_4p", "never_appeared", "opener", "early_1_4", "st_l5", "app_l5", "rotation", "bench",
            "lp0_x_rotation", "lp0_x_bench", "abs_new_x_st_l5", "cold_early", "cold_no_history", "cold_transfer"]
    rng = np.random.default_rng(3)
    bcols = ["logit_pA", "st_l5", "st_last", "st_season", "min_mu10", "min_mu10_sq", "log1p_miss", "opener_x_min_mu10",
             "never_appeared", "min_l3_10"]
    q = np.sort(rng.normal(0, 1, (31, 400)), 1)
    prm = {"candidate": candidate,
           "hookA": {"coef": {"intercept": 0.1, "logit_p_base": 1.1, **{c: float(rng.normal(0, .2)) for c in cols}},
                     "standardization": {"cols": cols, "mean": [0.1] * len(cols), "sd": [1.0] * len(cols)}},
           "hookB": {"coef": {c: float(rng.normal(0, .5)) for c in bcols}, "within_team_sd": {c: 1.0 for c in bcols}},
           "B1": {"edges_mu_reg": list(np.linspace(2, 35, 30)), "q": q.tolist(), "floor_target_reg": 1.85, "e_dur": 40.368},
           "B2": {"unknown_role_coef": [0.0, 1.0, 0.0, 0.0]},
           "status_adapter": R.fit_status_adapter(__import__("pandas").DataFrame(columns=["status", "played", "p_model"])),
           "B4_shock": {"kappa": {t: 0.5 for t in R.TIERS}, "ramp": {"1": -1.0, "2_3": -2.0, "4p": -3.0}, "soft_cap_regulation": 38.5}}
    return prm


def _toy_rows(rng, teams=2, n=12):
    import pandas as pd
    N = teams * n
    d = pd.DataFrame({"game_id": "G1", "team_id": np.repeat([f"T{i}" for i in range(teams)], n),
                      "player_id": [f"P{rng.integers(1e9):09d}" for _ in range(N)],
                      "rkey": np.where(rng.random(N) < .4, 0.0, np.round(rng.gamma(2, 30, N))),
                      "p_base": rng.uniform(.05, .98, N), "mu_hf": rng.uniform(2, 34, N), "sigma_hf": rng.uniform(3, 7, N),
                      "tgi": 6, "cold_start_class": "WARM", "h_app_last": 1.0, "h_st_last": rng.integers(0, 2, N).astype(float),
                      "h_app_l5": rng.uniform(0, 1, N), "h_st_l5": rng.uniform(0, 1, N), "h_app_n": 6.0, "h_st_n": 3.0,
                      "h_min_l3": rng.uniform(0, 34, N), "h_miss_streak": 0.0})
    return d


@pytest.mark.parametrize("cand", ["S9_CORE", "S9_FINAL"])
def test_end_to_end_identity_permutation_invariance(cand):
    """Shuffling rows and re-hashing every player id with fixed basketball features yields identical participation,
    starter, minutes-law outputs per player (Hook A, Hook B, B1, B2 and B4 included)."""
    rng = np.random.default_rng(21)
    d = _toy_rows(rng)
    d.loc[3, "h_miss_streak"] = 1.0; d.loc[3, "h_min_l3"] = 30.0               # a shock player (exercises B4)
    prm = _toy_params(cand)
    man = {f"G1|{t}": int((d['team_id'] == t).sum()) for t in d['team_id'].unique()}
    base = R.shadow_score(d, prm, man).set_index(d.index)
    for _ in range(5):
        perm = rng.permutation(len(d))
        d2 = d.iloc[perm].copy()
        d2["player_id"] = [f"Z{rng.integers(1e9):09d}" for _ in range(len(d2))]
        o2 = R.shadow_score(d2, prm, man).set_index(d2.index).loc[d.index]
        for c in ("role_rank_hf", "p_play_A", "p_start", "p_play", "mu_minutes", "b1_location", "b1_bin"):
            np.testing.assert_allclose(o2[c].to_numpy(float), base[c].to_numpy(float), rtol=0, atol=1e-12)
    for t in d["team_id"].unique():
        assert abs(base.loc[d["team_id"] == t, "p_start"].sum() - 5) < 1e-9


def test_clamped_inclusion_matches_enumeration():
    rng = np.random.default_rng(5)
    u = rng.normal(0, 1.5, 9)
    forced = np.zeros(9, bool); forced[[1, 4]] = True
    excl = np.zeros(9, bool); excl[[0]] = True
    pi = R.inclusion_probs_clamped(u, forced, excl)
    w = np.exp(u)
    tot, inc = 0.0, np.zeros(9)
    for S in itertools.combinations(range(9), 5):
        if not set(np.flatnonzero(forced)) <= set(S) or set(S) & set(np.flatnonzero(excl)):
            continue
        pr = np.prod(w[list(S)]); tot += pr; inc[list(S)] += pr
    np.testing.assert_allclose(pi, inc / tot, atol=1e-12)
    with pytest.raises(R.InfeasibleTeamState):
        R.inclusion_probs_clamped(u, np.r_[np.ones(6, bool), np.zeros(3, bool)], np.zeros(9, bool))
    S = R.cl_sample_clamped(u, forced, excl, rng.random((2000, 9)))
    assert (S.sum(1) == 5).all() and S[:, forced].all() and not S[:, excl].any()


def test_status_adapter_no_data_is_inert_and_order_is_enforced():
    import pandas as pd
    empty = R.fit_status_adapter(pd.DataFrame(columns=["status", "played", "p_model"]))
    assert all(v["posterior_shift"] == 0.0 for v in empty["statuses"].values())
    p = np.array([0.6, 0.6, 0.6, 0.6])
    np.testing.assert_array_equal(R.apply_status(p, ["OUT", "GTD", None, "SUSPENDED"], empty), [0, 0.6, 0.6, 0])
    rng = np.random.default_rng(1)
    obs = pd.concat([pd.DataFrame({"status": s, "played": (rng.random(n) < r).astype(float), "p_model": 0.7})
                     for s, n, r in (("DOUBTFUL", 400, .55), ("GTD", 400, .25), ("QUESTIONABLE", 400, .65), ("ACTIVE", 400, .9))])
    a = R.fit_status_adapter(obs)
    sh = [a["statuses"][s]["posterior_shift"] for s in ("DOUBTFUL", "GTD", "QUESTIONABLE")]
    assert sh[0] <= sh[1] <= sh[2] <= 0 <= a["statuses"]["ACTIVE"]["posterior_shift"]


def test_b1_location_exact_moment_and_cap():
    rng = np.random.default_rng(2)
    q = np.sort(rng.normal(0, 1, (5, 400)), 1)
    tgt = np.array([0.5, 3.0, 17.0, 31.0, 39.0]); s = np.array([2.0, 4.0, 6.0, 6.0, 5.0])
    m = R.b1_solve(tgt, s, q)
    np.testing.assert_allclose(np.clip(m[:, None] + s[:, None] * q, 0, 40).mean(1), tgt, atol=1e-9)
    assert np.isnan(R.b1_solve(np.array([40.5]), np.array([5.0]), q[:1]))[0]
    M = R.b1_draw(m, s, q, rng.random((1000, 5)), np.full(1000, 45.0))
    assert M.min() >= 0 and M.max() <= 45.0 + 1e-12


def test_shock_adjust_identity_without_shock_and_sign_with_shock():
    rng = np.random.default_rng(8)
    d = _toy_rows(rng)
    key = (d["game_id"] + "|" + d["team_id"]).to_numpy()
    tier = R.role_tier(R.role_rank_hash_free(d["rkey"], key))
    kap, ramp = {t: 0.6 for t in R.TIERS}, {"1": -1.0, "2_3": -2.0, "4p": -3.0}
    mu, p = d["mu_hf"].to_numpy(), d["p_base"].to_numpy()
    out, delta = R.shock_adjust(mu, p, d, key, ramp, kap, tier, 38.85)
    np.testing.assert_array_equal(out, mu); assert (delta == 0).all()
    d.loc[2, ["h_miss_streak", "h_min_l3", "h_app_l5"]] = [1.0, 32.0, 0.8]
    p2 = p.copy(); p2[2] = 0.05                                                 # fresh absence, unlikely to play
    out, delta = R.shock_adjust(mu, p2, d, key, ramp, kap, tier, 38.85)
    t0 = d["team_id"].to_numpy() == d.loc[2, "team_id"]
    assert delta[t0][0] > 0 and (out[t0 & (np.arange(len(d)) != 2)] >= mu[t0 & (np.arange(len(d)) != 2)]).all()
    np.testing.assert_array_equal(out[~t0], mu[~t0])


def test_twin_masks_clamp_and_preserve_teammates():
    rng = np.random.default_rng(4)
    act = rng.random((400, 10)) < 0.3
    tw = R.twin_conditional_masks(act, 7, 64, rng)
    assert tw.shape == (64, 10) and tw[:, 7].all()
    rowset = {tuple(r) for r in np.delete(act, 7, 1)}
    assert all(tuple(r) in rowset for r in np.delete(tw, 7, 1))


def test_scorer_requires_full_population_evidence_and_degrades_incomplete_teams():
    rng = np.random.default_rng(31)
    d = _toy_rows(rng)
    prm = _toy_params()
    with pytest.raises(R.IncompleteCandidatePopulation):
        R.shadow_score(d, prm)
    man = {f"G1|{t}": int((d["team_id"] == t).sum()) for t in d["team_id"].unique()}
    part = d.drop(index=[0, 1])                                   # team T0 loses two candidates
    o = R.shadow_score(part, prm, man)
    t0 = part["team_id"] == "T0"
    assert (o.loc[t0, "s9_disposition"] == "DEGRADED_INCOMPLETE_CANDIDATE_POPULATION").all()
    assert o.loc[t0, ["p_play", "mu_minutes", "b1_location"]].isna().all().all()
    full = R.shadow_score(d, prm, man)
    np.testing.assert_allclose(o.loc[~t0, "p_play"], full.loc[part.index[~t0], "p_play"])
    # upstream full-population rank accepted as-is
    d2 = part.assign(role_rank_hf=R.role_rank_hash_free(d["rkey"], d["game_id"] + "|" + d["team_id"])[2:])
    assert (R.shadow_score(d2, prm)["s9_disposition"] == "FIT").all()


def test_status_estimation_classification():
    import pandas as pd
    a = R.fit_status_adapter(pd.DataFrame(columns=["status", "played", "p_model"]))
    assert set(R.status_estimation_status(a).values()) == {R.UNESTIMATED}
