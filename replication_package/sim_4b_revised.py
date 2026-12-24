"""Comprehensive simulation + exact DTMC analysis for Paper 4b (JCC Revision).

Self-contained, reproducible script (20 independent RNG seeds, integer millisecond
timestamps, relative paths) covering:
  E1  : Exact DTMC solver (cross-checked against formal PRISM model
        prism/intrusion_fsm.pm) + 2,000-hour multi-seed Monte Carlo
        (20 independent seeds x 100 hours/seed) for C2 and C3, reporting:
          - Exact pooled Poisson 95% CIs (2,000 hours)
          - Inter-seed 95% Student-t CIs across the 20 independent seeds
          - Conditional binomial 95% CIs for the C2/C3 ratio
          - Fair matched-marginal independence baseline using pi_1 = a/(1-b+a)
  E2  : Event-level recall with uniform onset phase delta_on ~ U[0, 1/f)
        for independent misses and correlated (Gilbert-Elliott) occlusion.
  E2b : Pareto frontier (FA/hour vs Event Recall) across C2(N=3..6) and C3(g=0..4).
  E3  : Rule-induced confirmation latency (p50, p95, min) with uniform phase.
  E4  : ID-switch duplicate alerts comparing exact closed-form formula
        E = (1 - sigma)^(K - 1) * [1 + sigma * (f * D - K)] vs linear approx
        and Monte Carlo (q = 0 and q = 0.05).
  E5  : Perspective geometry: (a) 1D overlap vs clean foot-point vs occluded/noisy
        foot-point (0.45 m + 6 px jitter); (b) 2D sensitivity over camera height H
        x tilt angle theta (plus FOV/resolution diagnostics); (c) 2D sensitivity
        over camera height H x overlap threshold tau; plus person height h_p.
  E6  : Variable Frame Rate (VFR) with random drops + 20 ms jitter comparing
        strict Td = 1000 ms vs half-frame tolerance Td - 1/(2f) = 900 ms.
  E7  : Statistical power analysis for minimum background video hours (80% power,
        alpha = 0.05) to distinguish C2 vs C3 or estimate C3 within +/-30%.
"""
import argparse
import json
import math
import os
from collections import deque

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.path import Path as MPath
import numpy as np
from scipy import sparse
from scipy.sparse.linalg import spsolve
from scipy.stats import beta as beta_dist
from scipy.stats import chi2, norm, t as t_dist

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 9.5,
    "axes.titlesize": 9.8,
    "axes.labelsize": 9.5,
    "legend.fontsize": 8.0,
})

# Default parameters (matching Monitoring_AI: ai-cam/app/config.py)
F = 5.0
DT_MS = 200          # 1000 / F
N_DEF = 3
TD_MS = 1000
TD_STEPS = 5         # TD_MS // DT_MS
TC_MS = 5000
TC_STEPS = 25        # TC_MS // DT_MS
EXIT_DEF = 5
K_DEF = max(N_DEF, TD_STEPS + 1)  # 6

BASE_SEED = 20261204
N_SEEDS = 20
HOURS_PER_SEED = 100  # 20 seeds x 100 h = 2,000 hours total (>> 500 h)


# =============================================================================
# 1. EXACT DTMC SOLVER (IDENTICAL TO prism/intrusion_fsm.pm)
# =============================================================================
def dtmc_step(st, s, N=N_DEF, g=EXIT_DEF - 1, td_steps=TD_STEPS,
              tc_steps=TC_STEPS, exit_frames=EXIT_DEF):
    """Single-frame transition of the 7-tuple augmented DTMC:
       st = (s_prev, mode, inside, outside, age, armed, cd)
       mode: 0 = OUT (merged with EXITED), 1 = ENT, 2 = IN
    Matches prism/intrusion_fsm.pm guards and updates 1-to-1.
    """
    s_prev, mode, inside, outside, age, armed, cd = st
    cd_now = cd - 1 if cd > 0 else 0
    emit = 0
    if s == 1:
        if mode == 0:  # OUT -> ENT
            inside_n = 1
            age_n = 0
            if inside_n >= N and age_n >= td_steps:
                if armed == 1 and cd_now == 0:
                    emit = 1
                    return (1, 2, 0, 0, 0, 0, tc_steps), emit
                return (1, 2, 0, 0, 0, armed, cd_now), emit
            return (1, 1, min(inside_n, N), 0, age_n, 1, cd_now), emit
        elif mode == 1:  # ENT
            inside_n = min(inside + 1, N)
            age_n = min(age + 1, td_steps)
            if inside_n >= N and age_n >= td_steps:
                if armed == 1 and cd_now == 0:
                    emit = 1
                    return (1, 2, 0, 0, 0, 0, tc_steps), emit
                return (1, 2, 0, 0, 0, armed, cd_now), emit
            return (1, 1, inside_n, 0, age_n, 1, cd_now), emit
        else:  # IN
            return (1, 2, 0, 0, 0, armed, cd_now), emit
    else:  # s == 0
        if mode == 0:  # OUT
            return (0, 0, 0, 0, 0, 1, cd_now), 0
        elif mode == 1:  # ENT
            out_n = outside + 1
            if out_n >= exit_frames or out_n > g:
                return (0, 0, 0, 0, 0, 1, cd_now), 0
            age_n = min(age + 1, td_steps)
            return (0, 1, 0, out_n, age_n, 1, cd_now), 0
        else:  # IN
            out_n = outside + 1
            if out_n >= exit_frames:
                return (0, 0, 0, 0, 0, 1, cd_now), 0
            return (0, 2, 0, out_n, 0, armed, cd_now), 0


def solve_exact_dtmc(a, b, N=N_DEF, g=EXIT_DEF - 1, td_steps=TD_STEPS,
                     tc_steps=TC_STEPS, exit_frames=EXIT_DEF, f=F):
    """Build and solve the exact irreducible finite-state DTMC for the per-track
    FSM under 2-state Gilbert Markov noise P(0->1)=a, P(1->1)=b.

    Parameter g is the maximum consecutive s=0 frames tolerated in ENTERING
    without resetting t0:
      - g = 0             -> strict C3 (reset t0 on first s=0 in ENTERING)
      - g = 1, 2, 3       -> grace-period C3(g)
      - g = exit_frames-1 -> exact C2 (keep t0 until outside >= M)
    """
    assert 0 <= g <= exit_frames - 1

    # Single initial state matching PRISM model init: (s_prev=0, mode=0, inside=0, outside=0, age=0, armed=1, cd=0)
    init_state = (0, 0, 0, 0, 0, 1, 0)
    state_to_idx = {init_state: 0}
    idx_to_state = [init_state]
    q = deque([init_state])

    rows, cols, vals = [], [], []
    emit_prob = []

    while q:
        st = q.popleft()
        i = state_to_idx[st]
        p1 = b if st[0] == 1 else a
        p0 = 1.0 - p1
        ep = 0.0
        for s_val, prob in ((0, p0), (1, p1)):
            if prob <= 0.0:
                continue
            nxt, em = dtmc_step(st, s_val, N=N, g=g, td_steps=td_steps,
                                tc_steps=tc_steps, exit_frames=exit_frames)
            if nxt not in state_to_idx:
                state_to_idx[nxt] = len(idx_to_state)
                idx_to_state.append(nxt)
                q.append(nxt)
            j = state_to_idx[nxt]
            rows.append(j)
            cols.append(i)
            vals.append(prob)
            if em:
                ep += prob
        emit_prob.append(ep)

    n_st = len(idx_to_state)
    P_T = sparse.csc_matrix((vals, (rows, cols)), shape=(n_st, n_st))
    A = (P_T - sparse.eye(n_st, format="csc")).tolil()
    A[-1, :] = 1.0
    rhs = np.zeros(n_st, dtype=np.float64)
    rhs[-1] = 1.0
    pi = spsolve(A.tocsc(), rhs)
    pi = np.maximum(pi, 0.0)
    pi /= pi.sum()

    # Cross-check marginal P(s_prev = 1) == pi_1
    s1_mask = np.array([st[0] for st in idx_to_state], dtype=np.float64)
    pi1_solved = float(np.dot(pi, s1_mask))
    pi1_exact = a / (1.0 - b + a)
    assert abs(pi1_solved - pi1_exact) < 1e-11, f"Stationary check failed: {pi1_solved} vs {pi1_exact}"

    rate_per_frame = float(np.dot(pi, np.array(emit_prob)))
    rate_per_hour = 3600.0 * f * rate_per_frame
    return {
        "fa_per_hour": rate_per_hour,
        "fa_per_frame": rate_per_frame,
        "n_states": n_st,
        "pi1": pi1_exact,
        "pi1_err": abs(pi1_solved - pi1_exact),
    }


def exact_poisson_ci(count, hours, alpha=0.05):
    """Exact Garwood / chi-square 95% CI for Poisson rate (events/hour)."""
    lo = 0.0 if count == 0 else 0.5 * chi2.ppf(alpha / 2.0, 2 * count) / hours
    hi = 0.5 * chi2.ppf(1.0 - alpha / 2.0, 2 * (count + 1)) / hours
    return float(lo), float(hi)


def student_t_ci(samples, alpha=0.05):
    """Two-sided 95% Student-t CI across independent seeds."""
    arr = np.asarray(samples, dtype=np.float64)
    n = arr.size
    mean = float(arr.mean())
    if n < 2:
        return mean, 0.0, mean, mean
    sd = float(arr.std(ddof=1))
    se = sd / math.sqrt(n)
    half = float(t_dist.ppf(1.0 - alpha / 2.0, df=n - 1)) * se
    return mean, sd, max(0.0, mean - half), mean + half


def ratio_poisson_ci(c1, h1, c2, h2, alpha=0.05):
    """Exact conditional binomial 95% CI for ratio of two Poisson rates."""
    if c2 == 0:
        return None, None
    n = c1 + c2
    p_lo = 0.0 if c1 == 0 else beta_dist.ppf(alpha / 2.0, c1, n - c1 + 1)
    p_hi = 1.0 if c1 == n else beta_dist.ppf(1.0 - alpha / 2.0, c1 + 1, n - c1)
    r_lo = (h2 / h1) * (p_lo / (1.0 - p_lo)) if p_lo < 1.0 else float("inf")
    r_hi = (h2 / h1) * (p_hi / (1.0 - p_hi)) if p_hi < 1.0 else float("inf")
    return float(r_lo), float(r_hi)


# =============================================================================
# 2. MULTI-SEED VECTORIZED MONTE CARLO FOR E1 (20 SEEDS x 100h = 2,000 HOURS)
# =============================================================================
def mc_fa_one_seed(a, b, hours=HOURS_PER_SEED, n_tracks=100, N=N_DEF, g=EXIT_DEF - 1,
                   td_steps=TD_STEPS, tc_steps=TC_STEPS, exit_frames=EXIT_DEF,
                   f=F, rng=None, burnin_steps=200):
    """Vectorized exact integer-step FSM over n_tracks parallel stationary Markov tracks
    for a single RNG seed (with burn-in so each track starts in stationary state)."""
    hours_per_track = hours / n_tracks
    n_steps = int(round(hours_per_track * 3600 * f))
    total_steps = n_steps + burnin_steps
    pi1 = a / (1.0 - b + a)

    s_cur = rng.random(n_tracks) < pi1
    mode = np.zeros(n_tracks, dtype=np.int8)       # 0=OUT, 1=ENT, 2=IN
    inside = np.zeros(n_tracks, dtype=np.int16)
    outside = np.zeros(n_tracks, dtype=np.int16)
    age = np.zeros(n_tracks, dtype=np.int16)
    armed = np.ones(n_tracks, dtype=np.bool_)
    cd = np.zeros(n_tracks, dtype=np.int16)
    events = np.zeros(n_tracks, dtype=np.int64)

    chunk = 2000
    for start in range(0, total_steps, chunk):
        m = min(chunk, total_steps - start)
        u = rng.random((m, n_tracks))
        for t_idx in range(m):
            step_global = start + t_idx
            if step_global > 0:
                thresh = np.where(s_cur, b, a)
                s_cur = u[t_idx] < thresh
            cd = np.maximum(cd - 1, 0)

            s1 = s_cur
            s0 = ~s1

            from_out = s1 & (mode == 0)
            from_ent = s1 & (mode == 1)

            inside = np.where(from_out, 1, np.where(from_ent, inside + 1, inside))
            outside = np.where(s1, 0, outside)
            age = np.where(from_out, 0, np.where(from_ent, age + 1, age))
            mode = np.where(from_out, 1, mode)

            confirm = s1 & (mode == 1) & (inside >= N) & (age >= td_steps)
            if np.any(confirm):
                mode = np.where(confirm, 2, mode)
                emit = confirm & armed & (cd == 0)
                if np.any(emit):
                    if step_global >= burnin_steps:
                        events += emit
                    armed = np.where(emit, False, armed)
                    cd = np.where(emit, tc_steps, cd)

            outside = np.where(s0 & (mode != 0), outside + 1, outside)
            inside = np.where(s0, 0, inside)
            age = np.where(s0 & (mode == 1), age + 1, age)

            reset_ent = s0 & (mode == 1) & ((outside >= exit_frames) | (outside > g))
            exit_in = s0 & (mode == 2) & (outside >= exit_frames)
            to_out = reset_ent | exit_in
            if np.any(to_out):
                mode = np.where(to_out, 0, mode)
                outside = np.where(to_out, 0, outside)
                age = np.where(to_out, 0, age)
                armed = np.where(to_out, True, armed)

    return int(events.sum())


def mc_fa_multiseed(a, b, seeds, hours_per_seed=HOURS_PER_SEED, N=N_DEF, g=EXIT_DEF - 1,
                    td_steps=TD_STEPS, tc_steps=TC_STEPS, exit_frames=EXIT_DEF, f=F,
                    burnin_steps=200):
    """Run independent Monte Carlo simulation across len(seeds) independent RNG seeds.
    Each seed owns an independent slice of `hours_per_seed` 1-hour tracks (18,000 frames
    + burn-in) driven strictly by its own independent `np.random.default_rng(sd)`, while
    advancing the exact integer-step FSM in one vectorized pass across all tracks.
    """
    n_seeds = len(seeds)
    tracks_per_seed = int(hours_per_seed)
    n_tracks = n_seeds * tracks_per_seed
    n_steps = int(round(3600 * f))  # 1 hour per track -> hours_per_seed hours per seed
    total_steps = n_steps + burnin_steps
    pi1 = a / (1.0 - b + a)

    rngs = [np.random.default_rng(sd) for sd in seeds]
    s_cur = np.concatenate([r.random(tracks_per_seed) < pi1 for r in rngs])
    mode = np.zeros(n_tracks, dtype=np.int8)       # 0=OUT, 1=ENT, 2=IN
    inside = np.zeros(n_tracks, dtype=np.int16)
    outside = np.zeros(n_tracks, dtype=np.int16)
    age = np.zeros(n_tracks, dtype=np.int16)
    armed = np.ones(n_tracks, dtype=np.bool_)
    cd = np.zeros(n_tracks, dtype=np.int16)
    events = np.zeros(n_tracks, dtype=np.int64)

    chunk = 2000
    for start in range(0, total_steps, chunk):
        m = min(chunk, total_steps - start)
        u = np.concatenate([r.random((m, tracks_per_seed)) for r in rngs], axis=1)
        for t_idx in range(m):
            step_global = start + t_idx
            if step_global > 0:
                thresh = np.where(s_cur, b, a)
                s_cur = u[t_idx] < thresh
            cd = np.maximum(cd - 1, 0)

            s1 = s_cur
            s0 = ~s1

            from_out = s1 & (mode == 0)
            from_ent = s1 & (mode == 1)

            inside = np.where(from_out, 1, np.where(from_ent, inside + 1, inside))
            outside = np.where(s1, 0, outside)
            age = np.where(from_out, 0, np.where(from_ent, age + 1, age))
            mode = np.where(from_out, 1, mode)

            confirm = s1 & (mode == 1) & (inside >= N) & (age >= td_steps)
            if np.any(confirm):
                mode = np.where(confirm, 2, mode)
                emit = confirm & armed & (cd == 0)
                if np.any(emit):
                    if step_global >= burnin_steps:
                        events += emit
                    armed = np.where(emit, False, armed)
                    cd = np.where(emit, tc_steps, cd)

            outside = np.where(s0 & (mode != 0), outside + 1, outside)
            inside = np.where(s0, 0, inside)
            age = np.where(s0 & (mode == 1), age + 1, age)

            reset_ent = s0 & (mode == 1) & ((outside >= exit_frames) | (outside > g))
            exit_in = s0 & (mode == 2) & (outside >= exit_frames)
            to_out = reset_ent | exit_in
            if np.any(to_out):
                mode = np.where(to_out, 0, mode)
                outside = np.where(to_out, 0, outside)
                age = np.where(to_out, 0, age)
                armed = np.where(to_out, True, armed)

    seed_events = [
        int(events[s_idx * tracks_per_seed:(s_idx + 1) * tracks_per_seed].sum())
        for s_idx in range(n_seeds)
    ]
    seed_rates = [ev / float(hours_per_seed) for ev in seed_events]

    total_events = int(sum(seed_events))
    total_hours = int(n_seeds * hours_per_seed)
    rate_pooled = total_events / float(total_hours)
    p_lo, p_hi = exact_poisson_ci(total_events, total_hours)
    t_mean, t_sd, t_lo, t_hi = student_t_ci(seed_rates)
    return {
        "n_seeds": n_seeds,
        "hours_per_seed": hours_per_seed,
        "hours": total_hours,
        "events": total_events,
        "fa_per_hour": rate_pooled,
        "ci95_lo": p_lo,
        "ci95_hi": p_hi,
        "seed_mean": t_mean,
        "seed_sd": t_sd,
        "seed_t_ci95_lo": t_lo,
        "seed_t_ci95_hi": t_hi,
        "per_seed_rates": [round(r, 4) for r in seed_rates],
    }


# =============================================================================
# 3. SINGLE-TRACK INTEGER-MS FSM FOR E2, E3, E4, E6
# =============================================================================
def fsm_events_int(obs, ts_ms, N=N_DEF, td_ms=TD_MS, tc_ms=TC_MS,
                   exit_frames=EXIT_DEF, g=EXIT_DEF - 1, return_first_ms=False,
                   td_tol_ms=0):
    """Exact integer-ms FSM matching Monitoring_AI ai-cam/app/tasks/intrusion/state.py."""
    state = 0  # 0=OUT, 1=ENT, 2=IN
    inside = 0
    outside = 0
    first_ms = None
    last_ms = None
    armed = True
    ev = 0
    eff_td = td_ms - td_tol_ms

    for o, t in zip(obs, ts_ms):
        if o:
            inside += 1
            outside = 0
            if state == 0:
                state = 1
                first_ms = t
            if state == 1 and inside >= N and (t - first_ms) >= eff_td:
                state = 2
                if armed and (last_ms is None or (t - last_ms) >= tc_ms):
                    last_ms = t
                    armed = False
                    ev += 1
                    if return_first_ms:
                        return t
        else:
            outside += 1
            inside = 0
            if state == 1 and (outside >= exit_frames or outside > g):
                state = 0
                first_ms = None
                outside = 0
            elif state == 2 and outside >= exit_frames:
                state = 0
                armed = True
                first_ms = None
                outside = 0
    return None if return_first_ms else ev


def gen_gilbert_elliott_obs(n, q_marginal, b_miss, rng):
    """Generate binary detection sequence (True=detected, False=missed) where
    misses follow a 2-state Markov chain with marginal miss probability q_marginal
    and miss persistence P(miss_t | miss_{t-1}) = b_miss."""
    if q_marginal <= 0.0:
        return np.ones(n, dtype=bool)
    if b_miss <= q_marginal + 1e-12:
        return rng.random(n) >= q_marginal
    a_m = q_marginal * (1.0 - b_miss) / (1.0 - q_marginal)
    miss = np.empty(n, dtype=bool)
    miss[0] = rng.random() < q_marginal
    u = rng.random(n)
    for i in range(1, n):
        miss[i] = u[i] < (b_miss if miss[i - 1] else a_m)
    return ~miss


def eval_recall_phase(D_s, q_marginal, b_miss=0.0, N=N_DEF, g=EXIT_DEF - 1,
                      trials=10000, rng=None):
    """Event recall with uniform random onset phase delta_on ~ U[0, DT_MS)."""
    D_ms = D_s * 1000.0
    hits = 0
    for _ in range(trials):
        delta_on = rng.random() * DT_MS
        k_max = int(math.floor((D_ms - 1e-9 - delta_on) / DT_MS))
        if k_max < 0:
            continue
        n_in = k_max + 1
        ts = np.arange(n_in, dtype=np.int64) * DT_MS
        obs = gen_gilbert_elliott_obs(n_in, q_marginal, b_miss, rng)
        if fsm_events_int(obs, ts, N=N, g=g, return_first_ms=True) is not None:
            hits += 1
    p = hits / trials
    se = math.sqrt(p * (1.0 - p) / trials)
    return {"recall": p, "ci95_half": 1.96 * se}


# =============================================================================
# 4. RUN ALL EXPERIMENTS & GENERATE 300-DPI FIGURES
# =============================================================================
def run_all(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    rng = np.random.default_rng(BASE_SEED)
    seeds_c2 = [BASE_SEED + s for s in range(N_SEEDS)]
    seeds_c3 = [BASE_SEED + 1000 + s for s in range(N_SEEDS)]

    results = {
        "base_seed": BASE_SEED,
        "n_seeds": N_SEEDS,
        "hours_per_seed": HOURS_PER_SEED,
        "total_hours_per_point": N_SEEDS * HOURS_PER_SEED,
        "seeds_c2": seeds_c2,
        "seeds_c3": seeds_c3,
        "params": {"f": F, "N": N_DEF, "Td_s": 1.0, "Tc_s": 5.0, "M": EXIT_DEF, "K": K_DEF},
    }

    print(f"=== [E1] Exact DTMC + Multi-Seed Monte Carlo ({N_SEEDS} seeds x {HOURS_PER_SEED}h = {N_SEEDS*HOURS_PER_SEED}h) ===")
    a = 0.02
    b_grid = [0.02, 0.30, 0.50, 0.70, 0.80, 0.90]
    e1_rows = []
    for b in b_grid:
        dtmc_c2 = solve_exact_dtmc(a, b, N=N_DEF, g=EXIT_DEF - 1)
        dtmc_c3 = solve_exact_dtmc(a, b, N=N_DEF, g=0)
        mc_c2 = mc_fa_multiseed(a, b, seeds=seeds_c2, hours_per_seed=HOURS_PER_SEED, N=N_DEF, g=EXIT_DEF - 1)
        mc_c3 = mc_fa_multiseed(a, b, seeds=seeds_c3, hours_per_seed=HOURS_PER_SEED, N=N_DEF, g=0)

        pi1 = a / (1.0 - b + a)
        pi0 = 1.0 - pi1
        markov_ub = 3600.0 * F * pi0 * a * (b ** (K_DEF - 1))
        iid_pi1 = 3600.0 * F * (1.0 - pi1) * (pi1 ** K_DEF)
        iid_a = 3600.0 * F * (1.0 - a) * (a ** K_DEF)

        ratio_dtmc = dtmc_c2["fa_per_hour"] / dtmc_c3["fa_per_hour"] if dtmc_c3["fa_per_hour"] > 0 else None
        ratio_mc = mc_c2["fa_per_hour"] / mc_c3["fa_per_hour"] if mc_c3["fa_per_hour"] > 0 else None
        r_lo, r_hi = ratio_poisson_ci(mc_c2["events"], mc_c2["hours"], mc_c3["events"], mc_c3["hours"])

        row = {
            "b": b,
            "pi1": pi1,
            "dtmc_c2": dtmc_c2["fa_per_hour"],
            "dtmc_c3": dtmc_c3["fa_per_hour"],
            "dtmc_states_c2": dtmc_c2["n_states"],
            "dtmc_states_c3": dtmc_c3["n_states"],
            "mc_c2": mc_c2,
            "mc_c3": mc_c3,
            "markov_ub_eq6": markov_ub,
            "iid_matched_pi1": iid_pi1,
            "iid_naive_a": iid_a,
            "ratio_dtmc": ratio_dtmc,
            "ratio_mc": ratio_mc,
            "ratio_mc_ci95": [r_lo, r_hi],
            "diff_dtmc": dtmc_c2["fa_per_hour"] - dtmc_c3["fa_per_hour"],
        }
        e1_rows.append(row)
        print(
            f"b={b:.2f} (pi1={pi1:.4f}) | DTMC C2={dtmc_c2['fa_per_hour']:.4f} ({dtmc_c2['n_states']} st) | "
            f"MC C2={mc_c2['fa_per_hour']:.4f} [Pois {mc_c2['ci95_lo']:.4f},{mc_c2['ci95_hi']:.4f}; "
            f"20-seed t {mc_c2['seed_t_ci95_lo']:.4f},{mc_c2['seed_t_ci95_hi']:.4f}] | "
            f"DTMC C3={dtmc_c3['fa_per_hour']:.4f} ({dtmc_c3['n_states']} st) | "
            f"MC C3={mc_c3['fa_per_hour']:.4f} [Pois {mc_c3['ci95_lo']:.4f},{mc_c3['ci95_hi']:.4f}; "
            f"20-seed t {mc_c3['seed_t_ci95_lo']:.4f},{mc_c3['seed_t_ci95_hi']:.4f}] | "
            f"C2/C3={ratio_dtmc:.3f}"
        )
    results["E1"] = e1_rows

    # Verify Proposition 4: C2(N=6) == C3(g=0) exactly across b
    eq_check = []
    for b in [0.30, 0.50, 0.70, 0.90]:
        r_c2n6 = solve_exact_dtmc(a, b, N=6, g=EXIT_DEF - 1)["fa_per_hour"]
        r_c3g0 = solve_exact_dtmc(a, b, N=3, g=0)["fa_per_hour"]
        eq_check.append({"b": b, "C2_N6": r_c2n6, "C3_g0": r_c3g0, "abs_diff": abs(r_c2n6 - r_c3g0)})
    results["C2_N6_eq_C3_check"] = eq_check
    print("C2(N=6) == C3(g=0) max abs diff:", max(x["abs_diff"] for x in eq_check))

    print("\n=== [E2] Phase-aware Recall (Independent) ===")
    e2_ind = {}
    q_list = [0.0, 0.05, 0.10, 0.20, 0.30, 0.40]
    for D in [1.0, 1.5, 2.0, 3.0]:
        e2_ind[str(D)] = {
            "C2": [eval_recall_phase(D, q, 0.0, N=3, g=4, trials=10000, rng=rng)["recall"] for q in q_list],
            "C3": [eval_recall_phase(D, q, 0.0, N=3, g=0, trials=10000, rng=rng)["recall"] for q in q_list],
        }
        print(f"D={D:.1f}s | C2={[round(x,3) for x in e2_ind[str(D)]['C2']]} | C3={[round(x,3) for x in e2_ind[str(D)]['C3']]}")
    results["E2_q"] = q_list
    results["E2_independent"] = e2_ind

    print("\n=== [E2b] Pareto Frontier (FA/h vs Recall at D=2.0s, q=0.20) ===")
    configs = [
        ("C2 (N=3, g=4)", 3, 4),
        ("C3(g=3)", 3, 3),
        ("C3(g=2)", 3, 2),
        ("C3(g=1)", 3, 1),
        ("C2(N=4)", 4, 4),
        ("C2(N=5)", 5, 4),
        ("C3 = C2(N=6)", 3, 0),
    ]
    pareto_rows = []
    for label, N_val, g_val in configs:
        fa_b03 = solve_exact_dtmc(a, 0.30, N=N_val, g=g_val)["fa_per_hour"]
        fa_b05 = solve_exact_dtmc(a, 0.50, N=N_val, g=g_val)["fa_per_hour"]
        fa_b07 = solve_exact_dtmc(a, 0.70, N=N_val, g=g_val)["fa_per_hour"]
        rec_ind = eval_recall_phase(2.0, 0.20, 0.0, N=N_val, g=g_val, trials=15000, rng=rng)["recall"]
        rec_ge = eval_recall_phase(2.0, 0.20, 0.50, N=N_val, g=g_val, trials=15000, rng=rng)["recall"]
        rec_q10 = eval_recall_phase(2.0, 0.10, 0.0, N=N_val, g=g_val, trials=15000, rng=rng)["recall"]
        row = {
            "label": label, "N": N_val, "g": g_val,
            "fa_b03": fa_b03, "fa_b05": fa_b05, "fa_b07": fa_b07,
            "recall_D2_q10_ind": rec_q10,
            "recall_D2_q20_ind": rec_ind,
            "recall_D2_q20_ge50": rec_ge,
        }
        pareto_rows.append(row)
        print(f"{label:15s} | FA(0.3)={fa_b03:5.2f} | FA(0.5)={fa_b05:5.2f} | Rec(q=.1)={rec_q10:.3f} | Rec(q=.2,ind)={rec_ind:.3f} | Rec(q=.2,GE.5)={rec_ge:.3f}")
    results["E2b_pareto"] = pareto_rows

    print("\n=== [E3] Rule-induced Confirmation Latency (q=0.10, uniform phase) ===")
    lat_c2, lat_c3 = [], []
    ts_long = np.arange(300, dtype=np.int64) * DT_MS
    for _ in range(15000):
        delta_on = rng.random() * DT_MS
        obs = rng.random(300) >= 0.10
        t2 = fsm_events_int(obs, ts_long, N=3, g=4, return_first_ms=True)
        t3 = fsm_events_int(obs, ts_long, N=3, g=0, return_first_ms=True)
        if t2 is not None:
            lat_c2.append((delta_on + t2) / 1000.0)
        if t3 is not None:
            lat_c3.append((delta_on + t3) / 1000.0)
    lat_c2, lat_c3 = np.array(lat_c2), np.array(lat_c3)
    results["E3"] = {
        "C2": {"p50": float(np.percentile(lat_c2, 50)), "p95": float(np.percentile(lat_c2, 95)), "min": float(lat_c2.min())},
        "C3": {"p50": float(np.percentile(lat_c3, 50)), "p95": float(np.percentile(lat_c3, 95)), "min": float(lat_c3.min())},
    }
    print("E3:", results["E3"])

    print("\n=== [E4] ID-Switch Duplicate Alerts ===")
    e4_rows = []
    D_id = 60.0
    n_id = int(D_id * F)
    ts_id = np.arange(n_id, dtype=np.int64) * DT_MS
    for sigma in [0.0, 0.002, 0.005, 0.01]:
        exact_f = ((1.0 - sigma) ** (K_DEF - 1)) * (1.0 + sigma * (n_id - K_DEF))
        naive_f = 1.0 + sigma * n_id
        for q_val in (0.0, 0.05):
            reps = 5000
            counts = np.empty(reps, dtype=np.int32)
            for r in range(reps):
                obs = rng.random(n_id) >= q_val
                sw = np.flatnonzero(rng.random(n_id - 1) < sigma) + 1
                segs = np.split(obs, sw)
                tot_ev = 0
                for sg in segs:
                    if len(sg) > 0:
                        tot_ev += fsm_events_int(sg, ts_id[:len(sg)], N=3, g=4)
                counts[r] = tot_ev
            mean_v = float(counts.mean())
            ci_h = 1.96 * float(counts.std(ddof=1)) / math.sqrt(reps)
            if q_val == 0.0:
                m0, ci0 = mean_v, ci_h
            else:
                m05, ci05 = mean_v, ci_h
        row = {
            "sigma": sigma,
            "exact_formula": exact_f,
            "naive_formula": naive_f,
            "mc_q0": m0, "mc_q0_ci95": ci0,
            "mc_q05": m05, "mc_q05_ci95": ci05,
        }
        e4_rows.append(row)
        print(f"sigma={sigma:.3f} | exact={exact_f:.3f} | MC(q=0)={m0:.3f}+-{ci0:.3f} | MC(q=.05)={m05:.3f}+-{ci05:.3f} | naive={naive_f:.3f}")
    results["E4"] = e4_rows

    print("\n=== [E5] Perspective Geometry Sensitivity (Height H, Tilt theta, Threshold tau, Occlusion) ===")
    W_img, H_img, fpx = 1280, 720, 900.0
    roi_ground = [(-3.0, 8.0), (3.0, 8.0), (3.0, 14.0), (-3.0, 14.0)]

    def make_proj(H, tilt_deg):
        tilt = math.radians(tilt_deg)
        ct, st = math.cos(tilt), math.sin(tilt)
        def proj(X, Y, Z):
            depth = Y * ct + (H - Z) * st
            v = (H - Z) * ct - Y * st
            return W_img / 2.0 + fpx * X / depth, H_img / 2.0 + fpx * v / depth
        return proj

    def eval_geom_band(H, tilt_deg, tau=0.15, h_p=1.7, w_p=0.5, n_grid=75):
        proj = make_proj(H, tilt_deg)
        roi_pts = [proj(x, y, 0.0) for x, y in roi_ground]
        roi_path = MPath(roi_pts)
        # Check whether ROI stays inside vertical 720p FOV [0, H_img]
        roi_y_vals = [p[1] for p in roi_pts]
        roi_in_fov = (min(roi_y_vals) >= 0.0) and (max(roi_y_vals) <= H_img)
        # Vertical pixel height of a 1.7m person at near ROI edge Y = 8.0 m
        _, py_top = proj(0.0, 8.0, h_p)
        _, py_bot = proj(0.0, 8.0, 0.0)
        person_px_h = abs(py_bot - py_top)

        Ys = np.round(np.arange(3.0, 15.01, 0.1), 2)
        fp_ys, miss_ys = [], []
        for Y in Ys:
            pts = [proj(dx, Y + dy, z) for dx in (-w_p/2, w_p/2) for dy in (-w_p/2, w_p/2) for z in (0.0, h_p)]
            xs, ys = zip(*pts)
            x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
            gx, gy = np.meshgrid(np.linspace(x1, x2, n_grid), np.linspace(y1, y2, n_grid))
            ov = roi_path.contains_points(np.c_[gx.ravel(), gy.ravel()]).mean()
            if Y < 8.0 and ov >= tau:
                fp_ys.append(float(Y))
            if 8.0 <= Y <= 14.0 and ov < tau:
                miss_ys.append(float(Y))
        fp_w = (8.0 - min(fp_ys)) if fp_ys else 0.0
        miss_w = (14.0 - min(miss_ys)) if miss_ys else 0.0
        return fp_w, miss_w, roi_in_fov, person_px_h

    # 1D baseline + occluded/noisy foot-point at H=4m, tilt=25 deg
    proj_base = make_proj(4.0, 25.0)
    roi_path_base = MPath([proj_base(x, y, 0.0) for x, y in roi_ground])
    Ys_1d = np.round(np.arange(4.0, 16.01, 0.1), 2)
    ov_1d, foot_clean, foot_occ = [], [], []
    for Y in Ys_1d:
        pts = [proj_base(dx, Y + dy, z) for dx in (-0.25, 0.25) for dy in (-0.25, 0.25) for z in (0.0, 1.7)]
        xs, ys = zip(*pts)
        x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
        gx, gy = np.meshgrid(np.linspace(x1, x2, 90), np.linspace(y1, y2, 90))
        ov_1d.append(float(roi_path_base.contains_points(np.c_[gx.ravel(), gy.ravel()]).mean()))
        foot_clean.append(float(roi_path_base.contains_point(((x1 + x2) / 2.0, y2))))

        pts_o = [proj_base(dx, Y + dy, z) for dx in (-0.25, 0.25) for dy in (-0.25, 0.25) for z in (0.45, 1.7)]
        xso, yso = zip(*pts_o)
        ox1, oy1, ox2, oy2 = min(xso), min(yso), max(xso), max(yso)
        jit_y = rng.normal(0.0, 6.0, 400)
        in_pts = roi_path_base.contains_points(np.c_[np.full(400, (ox1 + ox2) / 2.0), oy2 + jit_y])
        foot_occ.append(float(in_pts.mean()))

    # 2D sensitivity grids: H x tilt (tau=0.15) and H x tau (tilt=25 deg)
    H_grid = [3.0, 4.0, 5.0, 6.0]
    tilt_grid = [15, 20, 25, 30, 35, 45]
    tau_grid = [0.10, 0.15, 0.25, 0.35, 0.50]

    mat_H_tilt = np.zeros((len(H_grid), len(tilt_grid)))
    mat_H_tilt_fov = np.zeros((len(H_grid), len(tilt_grid)), dtype=bool)
    mat_H_tilt_px = np.zeros((len(H_grid), len(tilt_grid)))
    for i, H_val in enumerate(H_grid):
        for j, t_val in enumerate(tilt_grid):
            fp_w, _, in_fov, px_h = eval_geom_band(H_val, t_val, tau=0.15, h_p=1.7)
            mat_H_tilt[i, j] = fp_w
            mat_H_tilt_fov[i, j] = in_fov
            mat_H_tilt_px[i, j] = px_h

    mat_H_tau = np.zeros((len(H_grid), len(tau_grid)))
    for i, H_val in enumerate(H_grid):
        for j, tau_v in enumerate(tau_grid):
            fp_w, _, _, _ = eval_geom_band(H_val, 25.0, tau=tau_v, h_p=1.7)
            mat_H_tau[i, j] = fp_w

    tau_sweep = {}
    for tau_v in tau_grid:
        fp_w, miss_w, _, _ = eval_geom_band(4.0, 25.0, tau=tau_v, h_p=1.7)
        tau_sweep[str(tau_v)] = {"fp_band_m": round(fp_w, 2), "miss_band_m": round(miss_w, 2)}

    hp_sweep = {}
    for hp_v in [1.5, 1.7, 1.9]:
        fp_w, miss_w, _, _ = eval_geom_band(4.0, 25.0, tau=0.15, h_p=hp_v)
        hp_sweep[str(hp_v)] = {"fp_band_m": round(fp_w, 2), "miss_band_m": round(miss_w, 2)}

    occ_fp_ys = [float(Y) for Y, pf in zip(Ys_1d, foot_occ) if pf >= 0.5 and Y < 8.0]
    occ_miss_ys = [float(Y) for Y, pf in zip(Ys_1d, foot_occ) if pf < 0.5 and 8.0 <= Y <= 14.0]
    results["E5"] = {
        "base_fp_band_m": round(8.0 - min([float(Y) for Y, o in zip(Ys_1d, ov_1d) if o >= 0.15 and Y < 8.0]), 2),
        "base_miss_band_m": round(14.0 - min([float(Y) for Y, o in zip(Ys_1d, ov_1d) if o < 0.15 and 8.0 <= Y <= 14.0]), 2),
        "occ45cm_foot_fp_band_m": round(8.0 - min(occ_fp_ys), 2) if occ_fp_ys else 0.0,
        "occ45cm_foot_miss_band_m": round(14.0 - min(occ_miss_ys), 2) if occ_miss_ys else 0.0,
        "H_grid": H_grid,
        "tilt_grid": tilt_grid,
        "tau_grid": tau_grid,
        "fp_band_matrix_H_x_tilt": np.round(mat_H_tilt, 2).tolist(),
        "roi_in_fov_H_x_tilt": mat_H_tilt_fov.tolist(),
        "person_px_h_Y8_H_x_tilt": np.round(mat_H_tilt_px, 1).tolist(),
        "fp_band_matrix_H_x_tau": np.round(mat_H_tau, 2).tolist(),
        "tau_sweep": tau_sweep,
        "hp_sweep": hp_sweep,
    }
    print("E5 H x tilt (m):", np.round(mat_H_tilt, 2).tolist())
    print("E5 H x tilt ROI in 720p FOV:", mat_H_tilt_fov.tolist())
    print("E5 H x tilt person px height at Y=8m:", np.round(mat_H_tilt_px, 1).tolist())
    print("E5 H x tau (m):", np.round(mat_H_tau, 2).tolist())

    print("\n=== [E6] VFR: Strict Td=1000ms vs Half-Frame Tolerance (Td - 100ms) ===")
    vfr_rows = []
    for d in [0.0, 0.2, 0.4, 0.6]:
        for tol_ms, mode_name in ((0, "strict_1000ms"), (100, "tol_900ms")):
            lat = []
            rec15, rec20 = 0, 0
            trials = 5000
            for _ in range(trials):
                on_ms = rng.random() * DT_MS
                base_ms = np.arange(0, 30000, DT_MS, dtype=np.float64)
                t_ms = base_ms + rng.normal(0.0, 20.0, base_ms.size)
                keep = rng.random(base_ms.size) >= d
                ts = np.sort(t_ms[keep])
                ts = ts[ts >= on_ms]
                obs = rng.random(ts.size) >= 0.10
                r = fsm_events_int(obs, ts, N=3, td_ms=TD_MS, g=4, return_first_ms=True, td_tol_ms=tol_ms)
                if r is not None:
                    lat.append((r - on_ms) / 1000.0)
                for D_ms, tag in ((1500.0, "15"), (2000.0, "20")):
                    m = ts <= on_ms + D_ms
                    if m.any() and fsm_events_int(obs[m], ts[m], N=3, td_ms=TD_MS, g=4, return_first_ms=True, td_tol_ms=tol_ms) is not None:
                        if tag == "15":
                            rec15 += 1
                        else:
                            rec20 += 1
            lat = np.array(lat)
            row = {
                "drop": d, "f_eff": F * (1.0 - d), "variant": mode_name,
                "lat_p50": float(np.percentile(lat, 50)),
                "lat_p95": float(np.percentile(lat, 95)),
                "recall_D1.5": rec15 / trials,
                "recall_D2.0": rec20 / trials,
            }
            vfr_rows.append(row)
            print(f"d={d:.1f} ({mode_name:13s}) | p50={row['lat_p50']:.2f}s p95={row['lat_p95']:.2f}s | R1.5={row['recall_D1.5']:.3f} R2.0={row['recall_D2.0']:.3f}")
    results["E6_vfr"] = vfr_rows

    print("\n=== [E7] Statistical Power Analysis (80% power, alpha=0.05) ===")
    z_a = norm.ppf(0.975)
    z_b = norm.ppf(0.80)
    power_rows = []
    for r in e1_rows:
        if r["b"] in (0.30, 0.50, 0.70):
            l1, l2 = r["dtmc_c2"], r["dtmc_c3"]
            T_req = ((z_a + z_b) ** 2) * (l1 + l2) / ((l1 - l2) ** 2)
            T_ci30_c3 = (z_a ** 2) / ((0.30 ** 2) * l2)
            power_rows.append({
                "b": r["b"], "lam_c2": round(l1, 3), "lam_c3": round(l2, 3),
                "hours_power80_c2_vs_c3": round(T_req, 1),
                "hours_ci30pct_c3": round(T_ci30_c3, 1),
            })
    results["E7_power"] = power_rows
    print("E7 power:", json.dumps(power_rows, indent=2))

    # Save JSON
    json_path = os.path.join(out_dir, "results_4b_revised.json")
    with open(json_path, "w", encoding="utf-8") as fp:
        json.dump(results, fp, indent=2, ensure_ascii=False)

    # =========================================================================
    # GENERATE PUBLICATION-QUALITY 300-DPI FIGURES
    # =========================================================================
    blue, orange, green, red, grey = "#1f62b5", "#d96b27", "#2c8a4b", "#c93b3b", "#6e6e6e"

    # --- Figure 3: Exact DTMC + Multi-seed 2,000h MC (95% CI) + Matched-pi1 Independence ---
    fig, ax = plt.subplots(figsize=(6.4, 3.8))
    bs = [r["b"] for r in e1_rows]
    ax.semilogy(bs, [r["dtmc_c2"] for r in e1_rows], "-", color=blue, lw=1.8, label="DTMC chính xác (PRISM), C2")
    ax.semilogy(bs, [r["dtmc_c3"] for r in e1_rows], "--", color=green, lw=1.8, label="DTMC chính xác (PRISM), C3")
    ax.semilogy(bs, [r["markov_ub_eq6"] for r in e1_rows], ":", color=orange, lw=1.6, label="Cận trên Markov, Công thức (6)")
    ax.semilogy(bs, [r["iid_matched_pi1"] for r in e1_rows], "^-.", color=grey, ms=5, lw=1.2, label="Độc lập cùng tần suất biên π₁")

    bs_c2 = [r["b"] for r in e1_rows if r["mc_c2"]["events"] > 0]
    y_c2 = [r["mc_c2"]["fa_per_hour"] for r in e1_rows if r["mc_c2"]["events"] > 0]
    err_c2 = [
        [r["mc_c2"]["fa_per_hour"] - r["mc_c2"]["ci95_lo"] for r in e1_rows if r["mc_c2"]["events"] > 0],
        [r["mc_c2"]["ci95_hi"] - r["mc_c2"]["fa_per_hour"] for r in e1_rows if r["mc_c2"]["events"] > 0],
    ]
    ax.errorbar(bs_c2, y_c2, yerr=err_c2, fmt="o", color=blue, ms=5, capsize=3, elinewidth=1.0,
                label=f"MC {N_SEEDS} seed × {HOURS_PER_SEED}h (KTC 95%), C2")

    bs_c3 = [r["b"] for r in e1_rows if r["mc_c3"]["events"] > 0]
    y_c3 = [r["mc_c3"]["fa_per_hour"] for r in e1_rows if r["mc_c3"]["events"] > 0]
    err_c3 = [
        [r["mc_c3"]["fa_per_hour"] - r["mc_c3"]["ci95_lo"] for r in e1_rows if r["mc_c3"]["events"] > 0],
        [r["mc_c3"]["ci95_hi"] - r["mc_c3"]["fa_per_hour"] for r in e1_rows if r["mc_c3"]["events"] > 0],
    ]
    ax.errorbar(bs_c3, y_c3, yerr=err_c3, fmt="d", color=green, ms=5, capsize=3, elinewidth=1.0,
                label=f"MC {N_SEEDS} seed × {HOURS_PER_SEED}h (KTC 95%), C3")

    if e1_rows[0]["mc_c3"]["events"] == 0:
        ub0_c3 = e1_rows[0]["mc_c3"]["ci95_hi"]
        ax.plot([0.02], [ub0_c3], marker="v", mfc="white", mec=green, ms=6.5, mew=1.3)
        ax.annotate("C3: 0 sự kiện / 2.000 giờ\n(cận trên 95%: 1,84×10⁻³)", xy=(0.02, ub0_c3), xytext=(0.11, 7e-4),
                    fontsize=7.5, color=green, arrowprops=dict(arrowstyle="->", color=green, lw=0.9))

    ax.set_xlabel("Xác suất duy trì báo nhầm giữa hai khung liên tiếp, b")
    ax.set_ylabel("Báo động sai / giờ (FA/giờ, thang log)")
    ax.set_ylim(3e-7, 4.5e2)
    ax.set_xlim(-0.02, 0.94)
    ax.grid(alpha=0.3, which="both")
    ax.legend(fontsize=7.4, frameon=True, framealpha=0.94, loc="lower right")
    fig.tight_layout()
    fig.savefig(os.path.join(out_dir, "fig3_fa_dtmc.png"), dpi=300)
    plt.close(fig)

    # --- Figure 4: Pareto Frontier FA/hour vs Recall ---
    fig, ax = plt.subplots(figsize=(6.4, 3.6))
    fa_p = [r["fa_b05"] for r in pareto_rows]
    rec_ind_p = [r["recall_D2_q20_ind"] for r in pareto_rows]
    rec_ge_p = [r["recall_D2_q20_ge50"] for r in pareto_rows]
    idx_g = [0, 1, 2, 3, 6]
    idx_n = [0, 4, 5, 6]

    ax.plot([fa_p[i] for i in idx_g], [rec_ind_p[i] for i in idx_g], "o-", color=blue, lw=1.8, ms=6,
            label="Họ ân hạn C3(g), bỏ sót độc lập (q = 0,20)")
    ax.plot([fa_p[i] for i in idx_n], [rec_ind_p[i] for i in idx_n], "s--", color=orange, lw=1.4, ms=5.5,
            label="Họ C2(N), bỏ sót độc lập (q = 0,20)")
    ax.plot([fa_p[i] for i in idx_g], [rec_ge_p[i] for i in idx_g], "d:", color=green, lw=1.6, ms=5.5,
            label=r"Họ ân hạn C3(g), bỏ sót tương quan ($b_{\mathrm{miss}}$ = 0,50)")

    offsets = {
        "C2 (N=3, g=4)": (-14, -15),
        "C3(g=3)": (-8, 8),
        "C3(g=2)": (-8, 8),
        "C3(g=1)": (-12, 8),
        "C2(N=4)": (6, -12),
        "C2(N=5)": (6, -10),
        "C3 = C2(N=6)": (7, -3),
    }
    for r in pareto_rows:
        dx, dy = offsets.get(r["label"], (5, 5))
        ax.annotate(r["label"], xy=(r["fa_b05"], r["recall_D2_q20_ind"]),
                    xytext=(dx, dy), textcoords="offset points", fontsize=7.6, color="#222222")

    ax.set_xlabel("Báo động sai mỗi giờ tại b = 0,50, a = 0,02 (FA/giờ, DTMC chính xác)")
    ax.set_ylabel("Recall cấp sự kiện (D = 2,0 s, q = 0,20)")
    ax.set_ylim(0.41, 0.93)
    ax.set_xlim(9.8, 17.2)
    ax.grid(alpha=0.3)
    ax.legend(fontsize=7.6, frameon=True, framealpha=0.94, loc="lower right")
    fig.tight_layout()
    fig.savefig(os.path.join(out_dir, "fig4_pareto_fa_recall.png"), dpi=300)
    plt.close(fig)

    # --- Figure 5: 3-Panel Perspective Geometry (1D occlusion + H x tilt + H x tau) ---
    fig, (ax1, ax2, ax3) = plt.subplots(1, 3, figsize=(9.6, 3.65), gridspec_kw={"width_ratios": [1.30, 1.08, 1.00]})

    ax1.plot(Ys_1d, ov_1d, color=blue, lw=1.6, label="Tỷ lệ giao O(B,R)")
    ax1.plot(Ys_1d, foot_clean, color=orange, ls="--", lw=1.35, label="Điểm chân (không che)")
    ax1.plot(Ys_1d, foot_occ, color=red, ls="-.", lw=1.35, label="Điểm chân (che 0,45 m + nhiễu)")
    ax1.axhline(0.15, color=grey, lw=0.8, ls=":")
    ax1.text(15.85, 0.18, "τ=0,15", ha="right", fontsize=7.0, color=grey)
    ax1.axvspan(8, 14, color=green, alpha=0.08)
    ax1.axvspan(4.9, 8.0, color=red, alpha=0.10)
    ax1.text(11.0, 1.05, "ROI thực", ha="center", fontsize=7.3, color=green)
    ax1.text(6.1, 0.84, "dải báo\nnhầm", ha="center", fontsize=7.0, color=red)
    ax1.set_xlabel("Khoảng cách theo trục nhìn, Y (m)", fontsize=8.5)
    ax1.set_ylabel("Giá trị / Xác suất trong ROI", fontsize=8.5)
    ax1.set_title("(a) Giao hộp vs. điểm chân (4 m, 25°)", fontsize=8.5)
    ax1.set_ylim(-0.05, 1.15)
    ax1.grid(alpha=0.3)
    ax1.legend(fontsize=6.9, frameon=True, framealpha=0.95, loc="upper center",
               bbox_to_anchor=(0.48, -0.22), ncol=1)

    im2 = ax2.imshow(mat_H_tilt, origin="lower", aspect="auto", cmap="YlOrRd", vmin=0.5, vmax=4.5)
    ax2.set_xticks(range(len(tilt_grid)))
    ax2.set_xticklabels([f"{t}°" for t in tilt_grid], fontsize=7.5)
    ax2.set_yticks(range(len(H_grid)))
    ax2.set_yticklabels([f"{h:.0f} m" for h in H_grid], fontsize=7.8)
    ax2.set_xlabel("Góc nghiêng camera θ", fontsize=8.5)
    ax2.set_ylabel("Độ cao lắp đặt H", fontsize=8.5)
    ax2.set_title("(b) Dải báo nhầm (m): H × θ (τ=0,15)", fontsize=8.5)
    for i in range(len(H_grid)):
        for j in range(len(tilt_grid)):
            val = mat_H_tilt[i, j]
            tag = "" if mat_H_tilt_fov[i, j] else "*"
            ax2.text(j, i, f"{val:.1f}".replace(".", ",") + tag, ha="center", va="center", fontsize=7.1,
                     color="white" if val > 2.8 else "#111111")

    im3 = ax3.imshow(mat_H_tau, origin="lower", aspect="auto", cmap="YlOrRd", vmin=0.5, vmax=4.5)
    ax3.set_xticks(range(len(tau_grid)))
    ax3.set_xticklabels([f"{t:.2f}".replace(".", ",") for t in tau_grid], fontsize=7.3)
    ax3.set_yticks(range(len(H_grid)))
    ax3.set_yticklabels([f"{h:.0f} m" for h in H_grid], fontsize=7.8)
    ax3.set_xlabel("Ngưỡng tỷ lệ giao τ", fontsize=8.5)
    ax3.set_title("(c) Dải báo nhầm (m): H × τ (25°)", fontsize=8.5)
    for i in range(len(H_grid)):
        for j in range(len(tau_grid)):
            val = mat_H_tau[i, j]
            ax3.text(j, i, f"{val:.1f}".replace(".", ","), ha="center", va="center", fontsize=7.2,
                     color="white" if val > 2.8 else "#111111")

    fig.subplots_adjust(left=0.07, right=0.885, top=0.90, bottom=0.31, wspace=0.28)
    cax = fig.add_axes([0.905, 0.31, 0.016, 0.59])
    cbar = fig.colorbar(im3, cax=cax)
    cbar.ax.tick_params(labelsize=7.4)
    cbar.set_label("Bề rộng dải báo nhầm (m)", fontsize=7.8)
    fig.text(0.56, 0.05, "*Lưu ý: dấu * ở (b) chỉ cấu hình mà ROI 6×6 m vượt biên khung dọc 720p.",
             ha="center", fontsize=7.2, color="#444444", style="italic")

    fig.savefig(os.path.join(out_dir, "fig5_geom_sensitivity.png"), dpi=300)
    plt.close(fig)

    print("\nALL DONE! Outputs saved to:", out_dir)
    return results


def main():
    parser = argparse.ArgumentParser(description="Run Paper 4b exact DTMC and multi-seed simulations.")
    parser.add_argument(
        "--out-dir",
        default=os.path.dirname(os.path.abspath(__file__)),
        help="Directory to write JSON results and 300-DPI PNG figures.",
    )
    args = parser.parse_args()
    run_all(args.out_dir)


if __name__ == "__main__":
    main()
