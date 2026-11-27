"""Chỉ số cấp sự kiện và kiểm định thống kê (Mục 7 của bài)."""
from __future__ import annotations

from itertools import combinations
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment
from scipy.stats import chi2


# ── ghép sự kiện ─────────────────────────────────────────────────────────
def match(lab: pd.DataFrame, al: pd.DataFrame, delta: float) -> dict:
    """Ghép một – một (Hungarian). lab: video,event_id,t_start_s,t_end_s ; al: video,t_alert_s.
    Trả về TP, FA, DUP, FN, tập sự kiện phát hiện được, độ trễ quy tắc (t_alert - t_start) của các TP,
    và nhãn từng cảnh báo (TP/DUP/FA)."""
    TP = FA = DUP = 0
    hit, lat, alert_kind = set(), [], []
    for v in sorted(set(lab.video) | set(al.video)):
        L = lab[lab.video == v].reset_index(drop=True)
        A = al[al.video == v].reset_index(drop=True)
        if len(A) == 0:
            continue
        if len(L) == 0:
            FA += len(A); alert_kind += [(v, t, "FA") for t in A.t_alert_s]; continue
        C = np.full((len(A), len(L)), 1e6)
        ta = A.t_alert_s.to_numpy(); ts = L.t_start_s.to_numpy(); te = L.t_end_s.to_numpy()
        ok = (ta[:, None] >= ts[None, :]) & (ta[:, None] <= te[None, :] + delta)
        C[ok] = (ta[:, None] - ts[None, :])[ok]
        r, c = linear_sum_assignment(C)
        matched = set()
        for i, j in zip(r, c):
            if C[i, j] < 1e6:
                TP += 1; matched.add(i); hit.add((v, L.event_id[j])); lat.append(ta[i] - ts[j])
                alert_kind.append((v, ta[i], "TP"))
        for i in range(len(A)):
            if i in matched:
                continue
            if ok[i].any():
                DUP += 1; alert_kind.append((v, ta[i], "DUP"))
            else:
                FA += 1; alert_kind.append((v, ta[i], "FA"))
    FN = len(lab) - TP
    return {"TP": TP, "FA": FA, "DUP": DUP, "FN": FN, "hit": hit, "lat": lat, "kinds": alert_kind}


def wilson(k: int, n: int, z: float = 1.96) -> Tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    ph = k / n
    den = 1 + z * z / n
    c = (ph + z * z / (2 * n)) / den
    h = z * np.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / den
    return (max(0.0, c - h), min(1.0, c + h))


def scores(m: dict, hours: float) -> dict:
    TP, FA, DUP, FN = m["TP"], m["FA"], m["DUP"], m["FN"]
    P = TP / (TP + FA) if TP + FA else float("nan")
    R = TP / (TP + FN) if TP + FN else float("nan")
    F1 = 2 * P * R / (P + R) if P and R and P + R else float("nan")
    lat = np.array(m["lat"]) if m["lat"] else np.array([np.nan])
    return {"TP": TP, "FA": FA, "DUP": DUP, "FN": FN, "precision": P, "recall": R, "f1": F1,
            "precision_ci": wilson(TP, TP + FA), "recall_ci": wilson(TP, TP + FN),
            "precision_strict": TP / (TP + FA + DUP) if TP + FA + DUP else float("nan"),
            "fa_per_h": FA / hours if hours else float("nan"), "dup_per_tp": DUP / TP if TP else float("nan"),
            "rule_latency_p50": float(np.nanpercentile(lat, 50)), "rule_latency_p95": float(np.nanpercentile(lat, 95))}


def bootstrap_f1(lab: pd.DataFrame, al: pd.DataFrame, delta: float, n_boot: int, seed: int) -> Tuple[float, float]:
    """Bootstrap theo cụm (phiên quay): lấy mẫu có hoàn lại các phiên."""
    rng = np.random.default_rng(seed)
    sess = lab.phien.unique()
    v_of = lab.groupby("phien").video.unique().to_dict()
    al_by_v = {v: g for v, g in al.groupby("video")}
    vals = []
    for _ in range(n_boot):
        pick = rng.choice(sess, size=len(sess), replace=True)
        Ls, As = [], []
        for n, s in enumerate(pick):
            for v in v_of[s]:
                tag = f"{v}#{n}"
                Ls.append(lab[lab.video == v].assign(video=tag))
                if v in al_by_v:
                    As.append(al_by_v[v].assign(video=tag))
        L = pd.concat(Ls); A = pd.concat(As) if As else al.iloc[:0]
        m = match(L, A, delta)
        P = m["TP"] / (m["TP"] + m["FA"]) if m["TP"] + m["FA"] else 0
        R = m["TP"] / (m["TP"] + m["FN"]) if m["TP"] + m["FN"] else 0
        vals.append(2 * P * R / (P + R) if P + R else 0)
    return (float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5)))


def mcnemar(hit_a: set, hit_b: set, all_ev: set) -> Tuple[int, int, float, float]:
    n01 = len((all_ev & hit_b) - hit_a)
    n10 = len((all_ev & hit_a) - hit_b)
    stat = (abs(n01 - n10) - 1) ** 2 / (n01 + n10) if n01 + n10 else 0.0
    return n01, n10, float(stat), float(chi2.sf(stat, 1)) if n01 + n10 else 1.0


def holm(pvals: Dict[str, float]) -> Dict[str, float]:
    items = sorted(pvals.items(), key=lambda kv: kv[1])
    m, out, run = len(items), {}, 0.0
    for i, (k, pv) in enumerate(items):
        run = max(run, min(1.0, (m - i) * pv)); out[k] = run
    return out


def icc_deff(lab: pd.DataFrame, hit: set) -> dict:
    """ICC (ANOVA một chiều) của biến phát hiện/không theo phiên, và DEFF = 1 + (m-1)ρ."""
    y = np.array([(v, e) in hit for v, e in zip(lab.video, lab.event_id)], float)
    d = pd.DataFrame({"g": lab.phien.to_numpy(), "y": y})
    g = d.groupby("g").y
    k, N = g.ngroups, len(d)
    if k < 2 or N <= k:
        return {"m": float(N / max(k, 1)), "rho": float("nan"), "deff": float("nan")}
    ybar = y.mean(); sizes = g.size(); means = g.mean()
    msb = float((sizes * (means - ybar) ** 2).sum() / (k - 1))
    msw = float(sum(((x - x.mean()) ** 2).sum() for _, x in g) / (N - k))
    n0 = (N - (sizes ** 2).sum() / N) / (k - 1)
    rho = max(0.0, (msb - msw) / (msb + (n0 - 1) * msw)) if (msb + (n0 - 1) * msw) > 0 else 0.0
    m = float(sizes.mean())
    return {"m": m, "rho": float(rho), "deff": 1 + (m - 1) * rho}


def sample_size(p: float = 0.9, e: float = 0.05, z: float = 1.96, deff: float = 1.0) -> int:
    return int(np.ceil(z * z * p * (1 - p) / (e * e) * deff))


# ── tham số nhiễu và đổi định danh ────────────────────────────────────────
def markov_ab(seqs: List[np.ndarray]) -> Tuple[float, float, int]:
    n00 = n01 = n10 = n11 = 0
    for s in seqs:
        s = np.asarray(s, bool)
        if s.size < 2:
            continue
        a, b = s[:-1], s[1:]
        n01 += int(np.sum(~a & b)); n00 += int(np.sum(~a & ~b))
        n11 += int(np.sum(a & b)); n10 += int(np.sum(a & ~b))
    a_ = n01 / (n00 + n01) if n00 + n01 else float("nan")
    b_ = n11 / (n10 + n11) if n10 + n11 else float("nan")
    return a_, b_, n00 + n01 + n10 + n11


def outside_sequences(flags: pd.DataFrame, lab: pd.DataFrame, col: str, guard: float = 1.0) -> List[np.ndarray]:
    """Chuỗi cờ s của các track ở các khung chắc chắn KHÔNG có xâm nhập (ngoài mọi khoảng nhãn ± guard)."""
    seqs = []
    for v, F in flags.groupby("video"):
        L = lab[lab.video == v]
        t = F.t.to_numpy()
        bad = np.zeros(len(F), bool)
        for ts, te in zip(L.t_start_s, L.t_end_s):
            bad |= (t >= ts - guard) & (t <= te + guard)
        G = F[~bad]
        for _, H in G.groupby("track_id"):
            H = H.sort_values("k")
            # cắt chuỗi khi track bị gián đoạn khung
            brk = np.where(np.diff(H.k.to_numpy()) > 1)[0] + 1
            for part in np.split(H[col].to_numpy(), brk):
                if part.size >= 2:
                    seqs.append(part)
    return seqs


def id_switch_rate(flags: pd.DataFrame, lab: pd.DataFrame, col: str) -> dict:
    """σ ≈ Σ(số track_id có s=1 trong sự kiện − 1) / Σ số khung của sự kiện, chỉ xét sự kiện 1 người."""
    sw = frames = n_ev = 0
    for _, e in lab[lab.so_nguoi == 1].iterrows():
        F = flags[(flags.video == e.video) & (flags.t >= e.t_start_s) & (flags.t <= e.t_end_s)]
        if F.empty:
            continue
        ids = F[F[col]].track_id.unique()
        sw += max(0, len(ids) - 1); frames += F.k.nunique(); n_ev += 1
    return {"sigma": sw / frames if frames else float("nan"), "switches": sw, "frames": frames, "events": n_ev}
