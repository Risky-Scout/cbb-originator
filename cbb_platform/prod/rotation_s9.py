"""Stage 09 rotation mechanisms (docs/audits/2026-11-28-stage9): SHADOW / research only, never consumed by the production
scorer while ENABLED is False (the default; no production code path imports this module).

Hook A  participation recalibration with the incumbent logit as offset:
        logit p = a + b * logit p0 + x' beta  (ridge on standardized x; a, b free). Confirmed unavailability is outside
        the model (deterministic zero upstream). Availability statuses enter only when estimable (see the evidence).
Hook B  starting lineup: conditional logit over the team's candidates with EXACTLY 5 starters,
        P(S) = prod_{i in S} w_i / e_5(w), w_i = exp(u_i) (a conditional-Poisson design). Starters participate;
        non-starters participate with q_i = clip((p_i - pi_i) / (1 - pi_i), 0, 1), which preserves p_i whenever
        pi_i <= p_i (the distortion when pi_i > p_i is measured, never hidden).
Hook C  minutes: start-conditioned empirical residual quantiles Q_{band, start} of z = (y - min_mu) / min_sigma
        (99 knots, unit-slope tails as PS2), raw r = clip(min_mu + min_sigma Q(U), 0, KMAX) D / E[D], then the
        weighted bounded projection  argmin sum_i (m_i - r_i)^2 / w_i + (R - rR)^2 / wR  s.t.  sum_i m_i + R = 5 D,
        0 <= m_i <= D * active_i, R >= 0 (R = minutes of players outside the candidate set). D = 40 + 5 K from the
        shared game OT state (one draw per game, both teams): the regulation constraint is exact and the OT interface
        is D; OT-law coherence (P8) is Stage 17's and is NOT certified here.
"""
from __future__ import annotations

import numpy as np

ID = "CBB_STAGE09_ROTATION_V1"
ENABLED = False                      # SHADOW: no production consumer
K_START = 5
REGULATION, OT_PERIOD, ON_COURT = 40.0, 5.0, 5
Z_KNOT = 2.3263478740408408
U_KNOTS = np.linspace(0.01, 0.99, 99)
QP_ITERS = 60


# ============================================================================ Hook A
def sigmoid(z):
    return 1.0 / (1.0 + np.exp(-np.clip(z, -35.0, 35.0)))


def logit(p):
    p = np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def ridge_logistic(X, y, offset, lam, free=2, iters=60, tol=1e-9, w=None):
    """IRLS; the first `free` columns unpenalized. X standardized by the caller."""
    beta = np.zeros(X.shape[1])
    pen = np.r_[np.zeros(free), np.full(X.shape[1] - free, lam)]
    sw = np.ones(len(y)) if w is None else w
    for _ in range(iters):
        p = sigmoid(offset + X @ beta)
        v = np.maximum(p * (1 - p), 1e-12) * sw
        H = (X * v[:, None]).T @ X + np.diag(pen)
        step = np.linalg.solve(H, X.T @ ((y - p) * sw) - pen * beta)
        beta += step
        if np.abs(step).max() < tol:
            break
    return beta, H


# ============================================================================ Hook B: exactly-k conditional logit (log domain)
class InfeasibleTeamState(ValueError):
    """A team-game whose eligible candidate set cannot field k starters; disposition is explicit, never repaired."""


def _lse(a, b):
    """log(exp a + exp b), evaluated only where the result is finite (both -inf -> -inf exactly; no warnings, no
    epsilons): max + log1p(exp(-|a - b|))."""
    a, b = np.broadcast_arrays(np.asarray(a, float), np.asarray(b, float))
    m = np.maximum(a, b)
    out = m.copy()
    fin = np.isfinite(m)
    out[fin] = m[fin] + np.log1p(exp0(-np.abs(a[fin] - b[fin])))
    return out


EXP_MIN = -708.0                     # below: exp(x) < 3.3e-308 (subnormal); returned as an exact 0, absolute error < 1e-307


def exp0(x):
    """exp(x) with exp(x <= -708) = 0 exactly and exp(-inf) = 0."""
    x = np.asarray(x, float)
    out = np.zeros_like(x)
    ok = x > EXP_MIN
    out[ok] = np.exp(x[ok])
    return out


def log_esp_prefix(u, k=K_START):
    """u: T x N utilities, -inf = not eligible. LP[:, j, r] = log e_r(exp u[:, :j]) (exact log-domain recursion)."""
    T, N = u.shape
    LP = np.full((T, N + 1, k + 1), -np.inf)
    LP[:, :, 0] = 0.0
    for j in range(N):
        uj = u[:, j, None]
        add = np.where(np.isfinite(uj), uj + LP[:, j, :-1], -np.inf)
        LP[:, j + 1, 1:] = _lse(LP[:, j, 1:], add)
    return LP


def log_esp_suffix(u, k=K_START):
    """LS[:, j, r] = log e_r(exp u[:, j:])."""
    return log_esp_prefix(u[:, ::-1], k)[:, ::-1, :]


def eligible_count(mask):
    return np.asarray(mask, bool).sum(axis=-1)


def check_team_states(u, mask, k=K_START):
    """Explicit disposition: every team needs >= k eligible candidates with finite utility; masked entries ignored."""
    mask = np.asarray(mask, bool)
    bad_feat = mask & ~np.isfinite(u)
    if bad_feat.any():
        raise ValueError(f"nonfinite utility for {int(bad_feat.sum())} eligible candidates (missing features)")
    n = eligible_count(mask)
    if (n < k).any():
        raise InfeasibleTeamState(f"{int((n < k).sum())} team states with fewer than {k} eligible candidates")


def log_inclusion(u, mask, k=K_START):
    """log pi_i = u_i + log e_{k-1}(u_{-i}) - log e_k(u); leave-one-out by prefix (+) suffix in the log domain, so no
    subtraction and no division of possibly-underflowed quantities. Returns (log_pi, log_ek); log_pi = -inf off-mask."""
    uu = np.where(mask, u, -np.inf)
    check_team_states(uu, mask, k)
    LP, LS = log_esp_prefix(uu, k), log_esp_suffix(uu, k)
    T, N = uu.shape
    loo = np.full((T, N), -np.inf)
    for a in range(k):
        loo = _lse(loo, LP[:, :N, a] + LS[:, 1:, k - 1 - a])
    lek = LP[:, N, k]
    lpi = np.where(mask, uu + loo - lek[:, None], -np.inf)
    return lpi, lek


def inclusion_probs(u, mask, k=K_START):
    lpi, _ = log_inclusion(u, mask, k)
    return exp0(lpi)


def cl_negll(beta, X, mask, y, k=K_START, l2=0.0):
    """Exact negative log likelihood of the observed k-subsets + 0.5 l2 |beta|^2, and its gradient.
    X: T x N x p (training-standardized, within-team demeaned), mask: T x N, y: T x N (exactly k ones on mask)."""
    u = np.where(mask, X @ beta, -np.inf)
    lpi, lek = log_inclusion(u, mask, k)
    ll = np.where(y > 0, u, 0.0).sum() - lek.sum()
    pi = exp0(lpi)
    g = np.einsum("tn,tnp->p", np.where(mask, y - pi, 0.0), np.where(mask[..., None], X, 0.0))
    return -ll + 0.5 * l2 * beta @ beta, -g + l2 * beta


def cl_sample(u, mask, U, k=K_START):
    """Exact conditional-Poisson draws for ONE team (u, mask: N; U: sims x N). P(take j | r left) =
    exp(u_j + log e_{r-1}(u_{j+1:}) - log e_r(u_{j:})), evaluated in the log domain. Returns sims x N bool."""
    uu = np.where(mask, u, -np.inf)[None, :]
    check_team_states(uu, np.asarray(mask, bool)[None, :], k)
    LS = log_esp_suffix(uu, k)[0]
    sims, N = U.shape[0], len(u)
    r = np.full(sims, k)
    out = np.zeros((sims, N), bool)
    for j in range(N):
        if not mask[j]:
            continue
        rr = np.maximum(r - 1, 0)
        lp = uu[0, j] + LS[j + 1, rr] - LS[j, np.maximum(r, 0)]
        pr = np.where(r > 0, exp0(np.minimum(lp, 0.0)), 0.0)
        take = U[:, j] < pr
        out[:, j] = take
        r = r - take
    if (out.sum(1) != k).any():
        raise RuntimeError("conditional-Poisson sampler produced a lineup without exactly k starters")
    return out


# ============================================================================ Hook C: start-conditioned minutes + projection
def residual_qmaps(z, band, start, n_bands):
    """Q[(b, s)] = 99 empirical quantiles of z; falls back to the band pool when a cell has < 200 rows."""
    Q = {}
    for b in range(n_bands):
        pool = z[band == b]
        for s in (0, 1):
            c = z[(band == b) & (start == s)]
            Q[(b, s)] = np.quantile(c if len(c) >= 200 else pool, U_KNOTS)
    return Q


def map_q(Ucol, zcol, q):
    v = np.interp(Ucol, U_KNOTS, q)
    v = np.where(zcol < -Z_KNOT, q[0] + (zcol + Z_KNOT), v)
    return np.where(zcol > Z_KNOT, q[-1] + (zcol - Z_KNOT), v)


def project(r, w, act, dur, rR, wR):
    """Weighted bounded projection (KKT, bisection on the multiplier). r, w, act: sims x n; dur, rR: sims; wR scalar.
    m_i = clip(r_i + lam w_i, 0, D) on active players, R = max(0, rR + lam wR), sum m + R = 5 D."""
    B = ON_COURT * dur
    lo = np.full(len(dur), -1e4)
    hi = np.full(len(dur), 1e4)
    for _ in range(QP_ITERS):
        mid = 0.5 * (lo + hi)
        m = np.where(act, np.clip(r + mid[:, None] * w, 0.0, dur[:, None]), 0.0)
        g = m.sum(1) + np.maximum(0.0, rR + mid * wR) - B
        pos = g > 0
        hi = np.where(pos, mid, hi)
        lo = np.where(pos, lo, mid)
    lam = 0.5 * (lo + hi)
    v = r + lam[:, None] * w
    free = act & (v > 0) & (v < dur[:, None])
    upper = act & (v >= dur[:, None])
    rfree = (rR + lam * wR) > 0
    num = B - (upper * dur[:, None]).sum(1) - np.where(free, r, 0).sum(1) - np.where(rfree, rR, 0)
    den = np.where(free, w, 0).sum(1) + np.where(rfree, wR, 0)
    lx = np.where(den > 0, num / np.where(den > 0, den, 1), lam)
    m2 = np.where(act, np.clip(r + lx[:, None] * w, 0.0, dur[:, None]), 0.0)
    R2 = np.maximum(0.0, rR + lx * wR)
    ok = np.abs(m2.sum(1) + R2 - B) < np.abs(np.where(act, np.clip(v, 0, dur[:, None]), 0).sum(1) + np.maximum(0, rR + lam * wR) - B) + 1e-12
    m = np.where(ok[:, None], m2, np.where(act, np.clip(v, 0.0, dur[:, None]), 0.0))
    R = np.where(ok, R2, np.maximum(0.0, rR + lam * wR))
    R = np.maximum(0.0, R + (B - m.sum(1) - R))              # absorb float residue in R (R is free in [0, inf))
    return m, R


def duration(Ugame, p_ot):
    K = np.searchsorted(np.cumsum(p_ot), Ugame, side="right").clip(0, len(p_ot) - 1)
    return REGULATION + OT_PERIOD * K


# ============================================================================ hash-free role rank (Stage 09 Phase 2 B2)
def role_rank_hash_free(key, group) -> np.ndarray:
    """Team minutes rank without an identifier tiebreak: rank 1 = largest key within `group`; members of a tied block all
    receive the block's AVERAGE rank (the expectation of an id-ordered rank under a uniformly random tie order). The
    result depends only on (key, group) - never on row order or player identifiers - so relabelling / re-hashing ids
    cannot change it. key = coalesce(pr_l5_min_per_app * pr_l5_appearances, 0) for the incumbent feature."""
    key = np.asarray(key, dtype=float)
    if not np.isfinite(key).all():
        raise ValueError("role rank key must be finite (coalesce missing L5 minutes to 0 before ranking)")
    _, g = np.unique(np.asarray(group), return_inverse=True)
    out = np.empty(len(key))
    for j in range(g.max() + 1 if len(g) else 0):
        ix = np.flatnonzero(g == j)
        v = -key[ix]
        o = np.argsort(v, kind="stable")
        vs = v[o]
        starts = np.flatnonzero(np.r_[True, vs[1:] != vs[:-1]])
        ends = np.r_[starts[1:], len(vs)]
        r = np.empty(len(ix))
        for s, e in zip(starts, ends):
            r[s:e] = 0.5 * (s + 1 + e)                       # average of positions s+1 .. e
        out[ix[o]] = r
    return out


# ============================================================================ S9 SHADOW candidate (Stage 09 closure)
# S9_CORE  = H_AB_clean (Hook A/B on hash-free inputs) + B1 empirical minutes law + B2 hash-free inputs / unknown-role prior
# S9_FINAL = S9_CORE + B4_shock (pregame shock-delta teammate reallocation + return ramp); status adapter in both.
# Every numeric parameter lives in the sealed rotation_s9_params.json (fitted on TRAIN; see the Stage 09 evidence).
import hashlib as _hashlib
import json as _json
from functools import lru_cache as _lru_cache
from pathlib import Path as _Path

import pandas as _pd

TIERS = ("TOP5_MINUTES", "ROTATION_6_8", "BENCH_9PLUS")
HISTORY_COLUMNS = ("tgi", "h_app_last", "h_st_last", "h_app_l5", "h_st_l5", "h_app_n", "h_st_n", "h_min_l3", "h_miss_streak")
DETERMINISTIC_OUT = ("OUT", "SUSPENDED", "INELIGIBLE", "LONG_TERM_OUT")
GRADED_STATUSES = ("DOUBTFUL", "GTD", "QUESTIONABLE", "ACTIVE")          # monotone order of the adapter (0 between Q and ACTIVE)
STARTER_CLAMPS = {"WILL_START": 1, "CONFIRMED_RESERVE": 0}
UNESTIMATED = "UNESTIMATED_BASELINE_PENDING_DATA"      # graded status with zero eligible estimation observations


class IncompleteCandidatePopulation(ValueError):
    """The scorer was not given evidence that each team's candidate population is complete."""


def status_estimation_status(adapter: dict) -> dict:
    """Per graded status: ESTIMATED (n > 0) or UNESTIMATED_BASELINE_PENDING_DATA (shift fixed at the prior 0)."""
    return {s: ("ESTIMATED" if r["n"] > 0 else UNESTIMATED) for s, r in adapter["statuses"].items()}
PARAMS = _Path(__file__).resolve().parent / "rotation_s9_params.json"
PARAMS_SHA256 = "98825f2d1bb2bc62c901f7d468e537fb146d791c22c4d6fc15b8f966eef75945"   # sealed Stage 09 closure (S9_CORE + status adapter)


class ParamsIntegrityError(RuntimeError):
    pass


@_lru_cache(maxsize=1)
def params() -> dict:
    raw = PARAMS.read_bytes()
    if PARAMS_SHA256 is None or _hashlib.sha256(raw).hexdigest() != PARAMS_SHA256:
        raise ParamsIntegrityError(f"{PARAMS.name}: sha256 mismatch")
    return _json.loads(raw)


def role_tier(rank) -> np.ndarray:
    r = np.asarray(rank, dtype=float)
    return np.where(r <= 5, TIERS[0], np.where(r <= 8, TIERS[1], TIERS[2]))


# ---------------------------------------------------------------------------- Hook A / Hook B designs (hash-free inputs)
def featA(d: _pd.DataFrame):
    """d needs p_base (participation from the frozen states WITH the hash-free rank), role_tier (from role_rank_hash_free),
    cold_start_class and HISTORY_COLUMNS. Returns (logit p_base, raw features)."""
    miss, n = d["h_miss_streak"].fillna(0), d["h_app_n"].fillna(0)
    lp0 = _pd.Series(logit(d["p_base"].to_numpy(float)), index=d.index)
    tier = d["role_tier"]
    X = _pd.DataFrame({
        "abs_new": ((miss == 1) & (n > 0)).astype(float), "abs_2_3": (miss.between(2, 3) & (n > 0)).astype(float),
        "abs_4p": ((miss >= 4) & (n > 0)).astype(float), "never_appeared": ((n == 0) & (d["tgi"] > 0)).astype(float),
        "opener": (d["tgi"] == 0).astype(float), "early_1_4": d["tgi"].between(1, 4).astype(float),
        "st_l5": d["h_st_l5"].fillna(0.0), "app_l5": d["h_app_l5"].fillna(0.0),
        "rotation": (tier == TIERS[1]).astype(float), "bench": (tier == TIERS[2]).astype(float),
        "lp0_x_rotation": lp0 * (tier == TIERS[1]), "lp0_x_bench": lp0 * (tier == TIERS[2]),
        "abs_new_x_st_l5": ((miss == 1) & (n > 0)) * d["h_st_l5"].fillna(0.0),
        "cold_early": (d["cold_start_class"] == "COLD_EARLY_SEASON").astype(float),
        "cold_no_history": (d["cold_start_class"] == "COLD_NO_HISTORY").astype(float),
        "cold_transfer": (d["cold_start_class"] == "COLD_TRANSFER_IN").astype(float)}, index=d.index)
    return lp0.to_numpy(), X


def designA(d, st=None):
    lp0, X = featA(d)
    if st is None:
        st = {"mean": X.mean().tolist(), "sd": X.std().replace(0, 1).tolist(), "cols": list(X.columns)}
    if list(X.columns) != list(st["cols"]):
        raise ValueError("Hook A design columns differ from the fitted standardization")
    return np.column_stack([np.ones(len(d)), lp0, (X.to_numpy() - np.array(st["mean"])) / np.array(st["sd"])]), st


def featB(d, pA):
    """d needs mu_core (S9 minutes mean, incumbent scale) and HISTORY_COLUMNS."""
    tg = d["tgi"].clip(lower=1)
    mm = d["mu_core"] / 10.0
    return _pd.DataFrame({
        "logit_pA": logit(np.asarray(pA, float)), "st_l5": d["h_st_l5"].fillna(0.0), "st_last": d["h_st_last"].fillna(0.0),
        "st_season": (d["h_st_n"].fillna(0) / tg).where(d["tgi"] > 0, 0.0), "min_mu10": mm, "min_mu10_sq": mm ** 2,
        "log1p_miss": np.log1p(d["h_miss_streak"].fillna(0)), "opener_x_min_mu10": (d["tgi"] == 0) * mm,
        "never_appeared": ((d["h_app_n"].fillna(0) == 0) & (d["tgi"] > 0)).astype(float),
        "min_l3_10": (d["h_min_l3"].fillna(d["mu_core"]) / 10.0)}, index=d.index)


def history_features(cand: _pd.DataFrame, lines: _pd.DataFrame) -> _pd.DataFrame:
    """Causal per-candidate history. cand: game_id, team_id, player_id, tip, as_of. lines: box lines game_id, team_id,
    player_id, tip, minutes, starter, knowable_at. Only SAME-team lines with tip < cand tip and knowable_at < as_of."""
    out = []
    L = lines.dropna(subset=["player_id"]).drop_duplicates(["game_id", "team_id", "player_id"], keep="last")
    look = {(r.game_id, r.team_id, r.player_id): (float(r.minutes or 0), bool(r.starter)) for r in L.itertuples(index=False)}
    tg = L.groupby(["team_id", "game_id"]).agg(tip=("tip", "first"), kat=("knowable_at", "max")).reset_index()
    for (gid, tid), c in cand.groupby(["game_id", "team_id"]):
        tip, aso = c["tip"].iat[0], c["as_of"].iat[0]
        gids = tg[(tg["team_id"] == tid) & (tg["tip"] < tip) & (tg["kat"] < aso)].sort_values("tip")["game_id"].tolist()
        n = len(gids)
        for p in c["player_id"]:
            v = [look.get((g, tid, p), (0.0, False)) for g in gids]
            app = np.array([float(m > 0) for m, _ in v]); st = np.array([float(s and m > 0) for m, s in v])
            mins = [m for m, _ in v if m > 0]
            miss = 0
            for x in app[::-1]:
                if x > 0:
                    break
                miss += 1
            out.append({"game_id": gid, "team_id": tid, "player_id": p, "tgi": n,
                        "h_app_last": app[-1] if n else np.nan, "h_st_last": st[-1] if n else np.nan,
                        "h_app_l5": app[-5:].mean() if n else np.nan, "h_st_l5": st[-5:].mean() if n else np.nan,
                        "h_app_n": float(app.sum()), "h_st_n": float(st.sum()),
                        "h_min_l3": float(np.mean(mins[-3:])) if mins else np.nan, "h_miss_streak": float(miss)})
    return _pd.DataFrame(out, columns=["game_id", "team_id", "player_id", *HISTORY_COLUMNS])


# ---------------------------------------------------------------------------- Hook B with status clamps
def inclusion_probs_clamped(u, forced, excluded, k=K_START):
    """Exact inclusion probabilities of the exactly-k conditional logit of ONE team given clamps: `forced` players
    ('will start') start with probability 1, `excluded` ('confirmed reserve', unavailable) with 0; the remaining
    k - |forced| seats follow the conditional logit over the rest. Infeasible clamps raise InfeasibleTeamState."""
    u = np.asarray(u, float); forced = np.asarray(forced, bool); excluded = np.asarray(excluded, bool) & ~forced
    kk = k - int(forced.sum())
    free = ~forced & ~excluded
    if kk < 0 or free.sum() < kk:
        raise InfeasibleTeamState(f"clamps infeasible: {int(forced.sum())} forced, {int(free.sum())} free, k = {k}")
    pi = forced.astype(float)
    if kk > 0:
        pi[free] = inclusion_probs(u[free][None], np.ones((1, int(free.sum())), bool), kk)[0]
    return pi


def cl_sample_clamped(u, forced, excluded, U, k=K_START):
    u = np.asarray(u, float); forced = np.asarray(forced, bool); excluded = np.asarray(excluded, bool) & ~forced
    kk = k - int(forced.sum())
    free = ~forced & ~excluded
    if kk < 0 or free.sum() < kk:
        raise InfeasibleTeamState("clamps infeasible")
    S = np.zeros(U.shape, bool)
    S[:, forced] = True
    if kk > 0:
        S[:, free] = cl_sample(u[free], np.ones(int(free.sum()), bool), U[:, free], kk)
    return S


# ---------------------------------------------------------------------------- status adapter (empirical Bayes, monotone)
def _pava(x, w):
    """Weighted isotonic (non-decreasing) regression by pool-adjacent-violators."""
    blocks = [[float(xi), float(wi), 1] for xi, wi in zip(x, w)]
    i = 0
    while i < len(blocks) - 1:
        if blocks[i][0] > blocks[i + 1][0] + 1e-15:
            a, b = blocks[i], blocks[i + 1]
            wt = a[1] + b[1]
            blocks[i] = [(a[0] * a[1] + b[0] * b[1]) / wt if wt > 0 else 0.5 * (a[0] + b[0]), wt, a[2] + b[2]]
            del blocks[i + 1]
            i = max(i - 1, 0)
        else:
            i += 1
    return np.concatenate([np.full(c, v) for v, _, c in blocks])


def fit_status_adapter(obs: _pd.DataFrame) -> dict:
    """obs: one row per pre-cutoff non-PROTECTED graded observation with columns status (GRADED_STATUSES), played (0/1),
    p_model (participation before the status). Raw shift theta_s = logit(mean y) - logit(mean p_model) per status with
    sampling variance v_s = 1 / (n_s ybar (1 - ybar)); between-status variance tau^2 by method of moments (>= 0);
    posterior theta_s tau^2 / (tau^2 + v_s); weighted PAVA projection onto DOUBTFUL <= GTD <= QUESTIONABLE <= 0 <= ACTIVE
    (0 enters as an anchor point of infinite weight). No status with n_s = 0 can move p (posterior = prior = 0)."""
    rows, raw = {}, {}
    for s in GRADED_STATUSES:
        o = obs[obs["status"] == s]
        n = int(len(o))
        if n == 0:
            rows[s] = {"n": 0, "raw_shift": None, "var": None}
            continue
        yb = float(np.clip(o["played"].mean(), 0.5 / n, 1 - 0.5 / n))
        pb = float(np.clip(o["p_model"].mean(), 1e-6, 1 - 1e-6))
        th, v = float(logit(yb) - logit(pb)), 1.0 / (n * yb * (1 - yb))
        rows[s] = {"n": n, "raw_shift": th, "var": v}
        raw[s] = (th, v)
    tau2 = 0.0
    if len(raw) >= 2:
        th = np.array([t for t, _ in raw.values()]); v = np.array([v for _, v in raw.values()])
        tau2 = float(max(0.0, th.var(ddof=1) - v.mean()))
    post = {s: (tau2 / (tau2 + raw[s][1]) * raw[s][0] if s in raw else 0.0) for s in GRADED_STATUSES}
    wts = {s: (1.0 / raw[s][1] if s in raw else 0.0) for s in GRADED_STATUSES}
    order = ["DOUBTFUL", "GTD", "QUESTIONABLE", "_ZERO", "ACTIVE"]
    x = [post.get(s, 0.0) for s in order]
    w = [wts.get(s, 0.0) if s != "_ZERO" else 1e12 for s in order]
    iso = dict(zip(order, _pava(x, w)))
    for s in GRADED_STATUSES:
        rows[s]["posterior_shift"] = float(iso[s]) if rows[s]["n"] > 0 else 0.0
        rows[s]["estimation_status"] = "ESTIMATED" if rows[s]["n"] > 0 else UNESTIMATED
    return {"statuses": rows, "tau2": tau2, "n_total": int(len(obs)),
            "order": "DOUBTFUL <= GTD <= QUESTIONABLE <= 0 <= ACTIVE", "deterministic_zero": list(DETERMINISTIC_OUT),
            "starter_clamps": STARTER_CLAMPS}


def apply_status(p, status, adapter: dict) -> np.ndarray:
    p = np.asarray(p, float).copy()
    st = np.asarray(status, dtype=object)
    for s in DETERMINISTIC_OUT:
        p[st == s] = 0.0
    for s, r in adapter["statuses"].items():
        m = (st == s) & (p > 0) & (p < 1)
        if m.any() and r["posterior_shift"]:
            p[m] = sigmoid(logit(p[m]) + r["posterior_shift"])
    return p


# ---------------------------------------------------------------------------- B1 empirical minutes law
def b1_bin(mu, mu_reg, edges) -> np.ndarray:
    return np.where(np.asarray(mu) <= 1.0 + 1e-9, 0, 1 + np.searchsorted(np.asarray(edges), mu_reg, side="right"))


def b1_solve(target, s, q, cap=REGULATION, iters=80):
    """Location m with mean_k clip(m + s q_k, 0, cap) == target exactly (discrete law of NQ midpoint quantiles);
    NaN (explicit disposition INFEASIBLE_UNDER_REGULATION_CAP) when target is not attainable."""
    target, s = np.asarray(target, float), np.asarray(s, float)
    f = lambda m: np.clip(m[:, None] + s[:, None] * q, 0.0, cap).mean(1)
    lo, hi = np.full(len(target), -10.0 * cap), np.full(len(target), 10.0 * cap)
    ok = (f(lo) < target) & (target < f(hi))
    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        up = f(mid) > target
        hi, lo = np.where(up, mid, hi), np.where(up, lo, mid)
    return np.where(ok, 0.5 * (lo + hi), np.nan)


def b1_draw(m, s, qrow, U, dur):
    """Minutes draws: Y_reg = clip(m + s q_{floor(U NQ)}, 0, 40); M = Y_reg D / 40 (D shared by the game)."""
    nq = qrow.shape[-1]
    k = np.minimum((U * nq).astype(int), nq - 1)
    q = np.take_along_axis(np.broadcast_to(qrow[None], (U.shape[0],) + qrow.shape), k[..., None], -1)[..., 0]
    return np.clip(m[None] + s[None] * q, 0.0, REGULATION) * (dur / REGULATION)[:, None]


def unknown_role_mu(mu_hf, opener, cold_no_history, coef):
    """B2 regularized unknown-role prior for rank-key-0 rows (no L5 minutes)."""
    X = np.column_stack([np.ones(len(mu_hf)), mu_hf, np.asarray(opener, float), np.asarray(cold_no_history, float)])
    return np.clip(X @ np.asarray(coef, float), 1.0, 45.0)


# ---------------------------------------------------------------------------- B4_shock (pregame shock delta)
def shock_set(d: _pd.DataFrame, reg_min=20.0, reg_apps=3) -> np.ndarray:
    return ((d["h_min_l3"].fillna(0) >= reg_min) & (d["h_app_n"].fillna(0) >= reg_apps) & (d["h_miss_streak"].fillna(0) >= 1)).to_numpy()


def streak_bucket(miss) -> np.ndarray:
    m = np.asarray(miss, float)
    return np.where(m <= 0, 0, np.where(m == 1, 1, np.where(m <= 3, 2, 3)))


def shock_adjust(mu, p, d: _pd.DataFrame, team_key, ramp, kappa, tier, soft_cap):
    """Returns (mu_adjusted, Delta per row's team). S empty in a team -> that team's mu are returned unchanged (exact).
    Shock players: mu_ret = mu + ramp[bucket]; Delta = sum_S (h_app_l5 h_min_l3 - p mu_ret); non-S teammates receive
    kappa[tier] * Delta * (40 - mu_i) / sum_k p_k (40 - mu_k); means soft-capped at soft_cap (regulation-equivalent)."""
    mu = np.asarray(mu, float); p = np.asarray(p, float)
    S = shock_set(d)
    out = mu.copy()
    delta = np.zeros(len(mu))
    touched = np.zeros(len(mu), bool)
    b = streak_bucket(d["h_miss_streak"].fillna(0))
    rmp = np.array([0.0, ramp["1"], ramp["2_3"], ramp["4p"]])
    keys = np.asarray(team_key)
    for k in np.unique(keys[S]):
        t = keys == k
        s_ = t & S
        mret = np.clip(mu[s_] + rmp[b[s_]], 1.0, 45.0)
        out[s_] = mret
        D = float((d["h_app_l5"].fillna(0).to_numpy()[s_] * d["h_min_l3"].fillna(0).to_numpy()[s_] - p[s_] * mret).sum())
        o = t & ~S
        head = np.maximum(REGULATION - mu[o], 0.0)
        den = float((p[o] * head).sum())
        if den > 0:
            kap = np.array([kappa[x] for x in np.asarray(tier)[o]])
            out[o] = mu[o] + kap * D * head / den
        delta[t] = D
        touched |= t
    capped = np.minimum(np.maximum(out, 1.0), np.maximum(soft_cap, mu))     # the cap never pushes a mean below its S9_CORE value
    return np.where(touched, capped, mu), delta


# ---------------------------------------------------------------------------- conditional twin pass
def twin_conditional_masks(act, i, m=64, rng=None):
    """m stratified draws of the teammates' activity A_{-i} from the already-sampled masks (rows = sims), with A_i = 1
    clamped: exact P(A_{-i} | A_i = 1) = P(A_{-i}) because participation is conditionally independent given p*.
    Used for players whose conditional law is draw-dependent and has no active draw (0 < p < 0.025)."""
    rng = np.random.default_rng(0) if rng is None else rng
    n = act.shape[0]
    idx = (np.arange(m) * n) // m + rng.integers(0, max(n // m, 1), m)
    tw = act[np.minimum(idx, n - 1)].copy()
    tw[:, i] = True
    return tw


# ---------------------------------------------------------------------------- end-to-end SHADOW scorer
def shadow_score(rows: _pd.DataFrame, prm: dict | None = None, roster_manifest: dict | None = None) -> _pd.DataFrame:
    """SHADOW outputs per candidate row (never consumed by pricing while ENABLED is False).
    rows: game_id, team_id, player_id, rkey (coalesce(pr_l5_min_per_app * pr_l5_appearances, 0)), p_base and mu_hf / sigma_hf
    (frozen marginal states evaluated WITH the hash-free rank), tgi, cold_start_class, HISTORY_COLUMNS; optional status
    (DETERMINISTIC_OUT / GRADED_STATUSES) and starter_clamp (WILL_START / CONFIRMED_RESERVE).
    Output depends on ids only as join keys: permuting rows or relabelling ids permutes the output identically.

    INPUT CONTRACT (full-roster scoring). The hash-free rank is a team-relative feature, so it must be computed over each
    team's FULL pregame candidate population (the population of feat.player_features). Either
      (a) rows carry role_rank_hf computed upstream on the full population, or
      (b) roster_manifest maps "game_id|team_id" -> the full candidate count, and rows are that full population.
    Neither -> IncompleteCandidatePopulation. Under (b) a team whose row count differs from the manifest gets disposition
    DEGRADED_INCOMPLETE_CANDIDATE_POPULATION and NaN predictive outputs (never silently re-ranked). Cold-start rows keep
    their own law (unknown-role prior + B1 table); completeness is about the ranking population, not about history."""
    prm = params() if prm is None else prm
    d = rows.copy()
    key = (d["game_id"].astype(str) + "|" + d["team_id"].astype(str)).to_numpy()
    degraded = np.zeros(len(d), bool)
    if "role_rank_hf" in d:
        if d["role_rank_hf"].isna().any():
            raise IncompleteCandidatePopulation("role_rank_hf supplied with missing values")
    elif roster_manifest is not None:
        cnt = _pd.Series(key).value_counts()
        for k, n in cnt.items():
            if roster_manifest.get(k) != int(n):
                degraded |= key == k
        d["role_rank_hf"] = role_rank_hash_free(d["rkey"].to_numpy(float), key)
    else:
        raise IncompleteCandidatePopulation("supply role_rank_hf from the full population or a roster_manifest")
    d["role_tier"] = role_tier(d["role_rank_hf"])
    k0 = (d["rkey"].to_numpy(float) == 0)
    mu = d["mu_hf"].to_numpy(float).copy()
    mu[k0] = unknown_role_mu(mu[k0], (d.loc[k0, "tgi"] == 0).to_numpy(), (d.loc[k0, "cold_start_class"] == "COLD_NO_HISTORY").to_numpy(),
                             prm["B2"]["unknown_role_coef"])
    d["mu_core"] = mu
    a, b = prm["hookA"], prm["hookB"]
    X, _ = designA(d, a["standardization"])
    pA = sigmoid(X @ np.array([a["coef"][c] for c in ["intercept", "logit_p_base"] + a["standardization"]["cols"]]))
    status = d["status"].to_numpy(dtype=object) if "status" in d else np.full(len(d), None, dtype=object)
    clamp = d["starter_clamp"].to_numpy(dtype=object) if "starter_clamp" in d else np.full(len(d), None, dtype=object)
    pA = apply_status(pA, status, prm["status_adapter"])
    out_mask = np.isin(status, DETERMINISTIC_OUT)
    F = featB(d, np.clip(pA, 1e-12, 1 - 1e-12))
    cols = list(b["coef"])
    u = F[cols].to_numpy() @ (np.array([b["coef"][c] for c in cols]) / np.array([b["within_team_sd"][c] for c in cols]))
    pi = np.zeros(len(d))
    disp = np.full(len(d), "FIT", dtype=object)
    disp[degraded] = "DEGRADED_INCOMPLETE_CANDIDATE_POPULATION"
    for k in np.unique(key[~degraded]):
        ix = np.flatnonzero(key == k)
        forced = clamp[ix] == "WILL_START"
        excl = (clamp[ix] == "CONFIRMED_RESERVE") | out_mask[ix]
        try:
            pi[ix] = inclusion_probs_clamped(u[ix], forced, excl)
        except InfeasibleTeamState:
            disp[ix] = "INFEASIBLE_STARTER_STATE"
    q = np.clip((pA - pi) / np.where(pi < 1, 1 - pi, 1.0), 0.0, 1.0)
    p_play = np.where(out_mask, 0.0, pi + (1 - pi) * q)
    if prm["candidate"] == "S9_FINAL":
        s4 = prm["B4_shock"]
        e_dur = prm["B1"]["e_dur"]
        mu, delta = shock_adjust(mu, p_play, d, key, s4["ramp"], s4["kappa"], d["role_tier"].to_numpy(),
                                 s4["soft_cap_regulation"] * e_dur / REGULATION)
    else:
        delta = np.zeros(len(d))
    sc = REGULATION / prm["B1"]["e_dur"]
    edges, Q = np.asarray(prm["B1"]["edges_mu_reg"]), np.asarray(prm["B1"]["q"])
    bn = b1_bin(mu, mu * sc, edges)
    tgt = np.minimum(np.where(bn == 0, prm["B1"]["floor_target_reg"], mu * sc), REGULATION - 1e-3)
    s = d["sigma_hf"].to_numpy(float) * sc
    m = b1_solve(tgt, s, Q[bn])
    if degraded.any():
        for arr in (pA, pi, p_play, mu, m):
            arr[degraded] = np.nan
    return _pd.DataFrame({"game_id": d["game_id"].to_numpy(), "team_id": d["team_id"].to_numpy(), "player_id": d["player_id"].to_numpy(),
                          "role_rank_hf": d["role_rank_hf"].to_numpy(), "p_play_A": pA, "p_start": pi, "p_play": p_play,
                          "mu_minutes": mu, "shock_delta": delta, "u_start": u, "b1_location": m, "b1_scale": s, "b1_bin": bn,
                          "s9_disposition": disp}, index=d.index)
