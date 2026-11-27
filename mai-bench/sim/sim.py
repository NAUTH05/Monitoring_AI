"""Monte Carlo + analytic checks for the per-track intrusion FSM (re-implemented
from ai-cam/app/tasks/intrusion/state.py logic, not imported)."""
import json, math
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10})
OUT = "/home/claude/sim/"
rng = np.random.default_rng(20261125)

F = 5.0          # processing fps (AI_PROCESSING_FPS default)
N = 3            # min_inside_frames
TD = 1.0         # dwell seconds
TC = 5.0         # cooldown seconds
EXIT = 5         # roi_exit_frames


def n_eff(N, TD, f):
    return max(N, math.ceil(TD * f - 1e-9) + 1)


def fsm_events(obs, f=F, N=N, TD=TD, TC=TC, EXIT=EXIT, return_first=False, strict=False):
    """obs: bool array per processed frame for one track. Returns #events
    (or index of first event)."""
    state = "OUT"; inside = 0; outside = 0; first = None; last = None; armed = True
    ev = 0
    for k, o in enumerate(obs):
        t = k / f
        if o:
            inside += 1; outside = 0
            if state in ("OUT", "EXITED"):
                state = "ENT"; first = t
            if state == "ENT":
                if inside >= N and (t - first) >= TD - 1e-9:
                    state = "IN"
                    if armed and (last is None or t - last >= TC - 1e-9):
                        last = t; armed = False; ev += 1
                        if return_first:
                            return k
        else:
            outside += 1; inside = 0
            if strict and state == "ENT":
                state = "OUT"; first = None
            if state in ("IN", "ENT") and outside >= EXIT:
                state = "EXITED"; armed = True; first = None
    return None if return_first else ev


def markov_seq(n, a, b):
    """2-state chain: P(0->1)=a, P(1->1)=b. Start stationary."""
    pi1 = a / (1 - b + a)
    x = np.empty(n, dtype=bool)
    x[0] = rng.random() < pi1
    u = rng.random(n)
    for i in range(1, n):
        x[i] = u[i] < (b if x[i - 1] else a)
    return x


res = {}
K = n_eff(N, TD, F)
res["n_eff"] = K
res["latency_confirm_s"] = (K - 1) / F

# ---- E1: false alarms per hour, person truly OUTSIDE, noisy inside flag ----
hours = 20
nfr = int(hours * 3600 * F)
rows = []
a = 0.02
for b in [0.02, 0.3, 0.5, 0.7, 0.8, 0.9]:
    x = markov_seq(nfr, a, b)
    ev = fsm_events(x)
    ev_s = fsm_events(x, strict=True)
    pi0 = (1 - b) / (1 - b + a)
    # analytic: rate of 1-runs of length >= K  (upper bound; ignores re-arm/cooldown)
    lam = 3600 * F * pi0 * a * b ** (K - 1)
    lam_iid = 3600 * F * (1 - a) * a * a ** (K - 1)  # naive independence with p=a
    rows.append({"b": b, "sim_per_h": ev / hours, "sim_strict_per_h": ev_s / hours, "markov_per_h": lam,
                 "iid_per_h": lam_iid})
res["E1"] = rows

# ---- E2: recall vs per-frame miss prob q and true dwell D ----
E2 = {}
trials = 4000
for D in [1.0, 1.5, 2.0, 3.0]:
    rec = []
    for q in [0.0, 0.05, 0.1, 0.2, 0.3, 0.4]:
        nin = int(round(D * F))
        hit = 0
        for _ in range(trials):
            obs = rng.random(nin) >= q
            obs = np.concatenate([obs, np.zeros(EXIT + 2, bool)])
            if fsm_events(obs) > 0:
                hit += 1
        rec.append(hit / trials)
    E2[str(D)] = rec
res["E2_q"] = [0.0, 0.05, 0.1, 0.2, 0.3, 0.4]
res["E2"] = E2

# ---- E3: latency distribution (onset phase uniform), q=0.1, long dwell ----
lat = []
for _ in range(20000):
    phase = rng.random() / F
    obs = rng.random(200) >= 0.1
    k = fsm_events(obs, return_first=True)
    if k is not None:
        lat.append(phase + k / F)
lat = np.array(lat)
res["E3"] = {"p50": float(np.percentile(lat, 50)), "p95": float(np.percentile(lat, 95)),
             "min": float(lat.min())}

# ---- E4: ID switch duplicates: one person inside 60 s, ID switch rate s per frame ----
E4 = []
for s in [0.0, 0.002, 0.005, 0.01]:
    tot = 0
    reps = 2000
    for _ in range(reps):
        n = int(60 * F)
        obs = rng.random(n) >= 0.05
        sw = np.flatnonzero(rng.random(n) < s)
        segs = np.split(obs, sw)
        tot += sum(fsm_events(sg) for sg in segs if len(sg))
    E4.append({"switch_per_frame": s, "events_per_true": tot / reps})
res["E4"] = E4

# ---- E5: perspective geometry: bbox-overlap vs foot point ----
H, tilt, fpx, W_img, H_img = 4.0, math.radians(25), 900.0, 1280, 720
def proj(X, Y, Z):
    # camera at (0,0,H) looking toward +Y, tilted down
    yc = Y; zc = Z - H
    zc_cam = yc * math.cos(tilt) - zc * math.sin(tilt) * -1
    depth = yc * math.cos(tilt) + (H - Z) * math.sin(tilt)
    v = (H - Z) * math.cos(tilt) - yc * math.sin(tilt)
    return W_img / 2 + fpx * X / depth, H_img / 2 + fpx * v / depth
roi_ground = [(-3, 8), (3, 8), (3, 14), (-3, 14)]
roi_img = [proj(x, y, 0) for x, y in roi_ground]
from matplotlib.path import Path as MPath
roi_path = MPath(roi_img)
def bbox(Y, X=0.0, h=1.7, w=0.5):
    pts = [proj(X + dx, Y + dy, z) for dx in (-w/2, w/2) for dy in (-w/2, w/2) for z in (0, h)]
    xs, ys = zip(*pts)
    return min(xs), min(ys), max(xs), max(ys)
def overlap(bb, n=120):
    x1, y1, x2, y2 = bb
    gx, gy = np.meshgrid(np.linspace(x1, x2, n), np.linspace(y1, y2, n))
    return roi_path.contains_points(np.c_[gx.ravel(), gy.ravel()]).mean()
Ys = np.round(np.arange(4.0, 16.01, 0.1), 2)
ov = [overlap(bbox(Y)) for Y in Ys]
foot = [roi_path.contains_point(((bbox(Y)[0] + bbox(Y)[2]) / 2, bbox(Y)[3])) for Y in Ys]
fp_band = [float(Y) for Y, o in zip(Ys, ov) if o >= 0.15 and Y < 8]
res["E5"] = {"false_inside_from_Y": min(fp_band) if fp_band else None,
             "roi_near_edge": 8.0,
             "band_width_m": (8.0 - min(fp_band)) if fp_band else 0}
# lateral
Xs = np.round(np.arange(0, 5.01, 0.05), 2)
ovx = [overlap(bbox(11.0, X=X)) for X in Xs]
lat_band = [float(X) for X, o in zip(Xs, ovx) if o >= 0.15 and X > 3]
res["E5"]["lateral_false_inside_to_X"] = max(lat_band) if lat_band else None

json.dump(res, open(OUT + "results.json", "w"), indent=2)

# ---------- figures ----------
blue, orange, green, grey = "#2a6fdb", "#e07b39", "#3a9d5d", "#7a7a7a"

fig, ax = plt.subplots(figsize=(6.2, 3.4))
bs = [r["b"] for r in rows]
ax.semilogy(bs, [max(r["sim_per_h"], 1e-3) for r in rows], "o-", color=blue, label="Mô phỏng, FSM hiện tại")
ax.semilogy(bs, [max(r["sim_strict_per_h"],1e-3) for r in rows], "d-", color=green, label="Mô phỏng, biến thể reset dwell")
ax.semilogy(bs, [r["markov_per_h"] for r in rows], "s--", color=orange, label="Mô hình Markov (công thức 6)")
ax.semilogy(bs, [r["iid_per_h"] for r in rows], "^:", color=grey, label="Giả định độc lập (pᴷ)")
ax.set_xlabel("Xác suất duy trì báo nhầm giữa hai khung liên tiếp, b")
ax.set_ylabel("Báo động sai / giờ (log)")
ax.grid(alpha=.3, which="both"); ax.legend(fontsize=8, frameon=False)
fig.tight_layout(); fig.savefig(OUT + "fig_fa.png", dpi=220); plt.close(fig)

fig, ax = plt.subplots(figsize=(6.2, 3.4))
cols = [grey, orange, blue, green]
for c, (D, r) in zip(cols, E2.items()):
    ax.plot(res["E2_q"], r, "o-", color=c, label=f"Lưu trú thực D = {D} s")
ax.set_xlabel("Xác suất bỏ sót trên một khung hình, q")
ax.set_ylabel("Recall cấp sự kiện")
ax.set_ylim(-0.03, 1.03); ax.grid(alpha=.3); ax.legend(fontsize=8, frameon=False)
fig.tight_layout(); fig.savefig(OUT + "fig_recall.png", dpi=220); plt.close(fig)

fig, ax = plt.subplots(figsize=(6.2, 3.2))
ax.plot(Ys, ov, color=blue, label="Tỷ lệ giao O(B,R)")
ax.plot(Ys, np.array(foot, float), color=orange, ls="--", label="Điểm chân trong ROI (0/1)")
ax.axhline(0.15, color=grey, lw=.8, ls=":"); ax.text(15.9, 0.17, "τ = 0,15", ha="right", fontsize=8, color=grey)
ax.axvspan(8, 14, color=green, alpha=.08); ax.text(11, 1.03, "ROI thực trên mặt đất", ha="center", fontsize=8, color=green)
if fp_band:
    ax.axvspan(min(fp_band), 8, color="#d64545", alpha=.12)
    ax.text((min(fp_band) + 8) / 2, 0.55, "vùng\nbáo nhầm", ha="center", fontsize=8, color="#d64545")
ax.set_xlabel("Khoảng cách từ camera theo phương nhìn, Y (m)"); ax.set_ylabel("Giá trị")
ax.set_ylim(-0.05, 1.12); ax.grid(alpha=.3); ax.legend(fontsize=8, frameon=False, loc="center right")
fig.tight_layout(); fig.savefig(OUT + "fig_geom.png", dpi=220); plt.close(fig)

print(json.dumps(res, indent=1))

miss = [float(Y) for Y, o in zip(Ys, ov) if o < 0.15 and 8 <= Y <= 14]
res["E5"]["miss_band_from_Y"] = min(miss) if miss else None
json.dump(res, open(OUT + "results.json", "w"), indent=2)
print("miss", res["E5"])
