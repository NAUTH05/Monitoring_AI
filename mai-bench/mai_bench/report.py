"""Tính toàn bộ số liệu cho phần thực nghiệm và xuất theo đúng các mục cần điền trong bài.

Đầu ra trong <out>/report/:
  results.json      : mọi giá trị (máy đọc được)
  results.md        : bảng tra cứu "mục trong bài → giá trị" để điền vào bản thảo
  table6.csv, table6_strata.csv, table7.csv, mcnemar.csv, sweep_val.csv
  fig6_pr.png       : đường cong precision – recall theo τ (Hình 6)
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from . import metrics as M
from .common import CONFIGS, det_path, labels, negatives, out_dir, p, read_jsonl_gz, videos
from .rules import alerts_for_video


def _durations(vids: pd.DataFrame, cfg: dict) -> dict:
    d = {}
    for v in vids.video:
        path = det_path(cfg, v)
        if not path.exists():
            continue
        last = 0.0; ti = []
        for i, r in enumerate(read_jsonl_gz(path)):
            if i == 0:
                continue
            last = r["t"]; ti.append(r["ti"])
        d[v] = (last, ti)
    return d


def _alerts(cfg, vids, cname, repo=None, **ov) -> pd.DataFrame:
    rows = []
    for _, v in vids.iterrows():
        if det_path(cfg, v.video).exists():
            rows += alerts_for_video(cfg, v.video, v.roi_file, cname, repo=repo, **ov)
    return pd.DataFrame(rows, columns=["video", "config", "t_alert_s", "track_id"])


def _fmt(x, nd=3):
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return "—"
    if isinstance(x, (tuple, list)):
        return "[" + ", ".join(_fmt(y, nd) for y in x) + "]"
    if isinstance(x, float):
        return f"{x:.{nd}f}".replace(".", ",")
    return str(x)


def run(cfg: dict, repo: str | None = None) -> dict:
    E = cfg["eval"]; F = cfg["fsm"]
    delta, seed = float(E["delta_s"]), int(E.get("seed", 2026))
    out = out_dir(cfg, "report")
    vids, lab, neg = videos(cfg), labels(cfg), negatives(cfg)
    dur = _durations(vids, cfg)
    res: dict = {"config": {k: F[k] for k in ("f", "person_conf", "tau", "N", "Td_ms", "Tc_ms", "M", "L")},
                 "delta_s": delta}

    # ── dữ liệu ──────────────────────────────────────────────────────────
    hours = {s: sum(dur[v][0] for v in vids[vids.split == s].video if v in dur) / 3600 for s in vids.split.unique()}
    ti_all = np.concatenate([np.array(dur[v][1]) for v in dur]) if dur else np.array([np.nan])
    res["data"] = {"cameras": int(vids.camera_id.nunique()), "sessions": int(vids.phien.nunique()),
                   "videos": int(len(vids)), "hours_by_split": hours,
                   "hours_total": float(sum(hours.values())),
                   "events_by_split": lab.groupby("split").size().to_dict(),
                   "events_by_stratum_test": lab[lab.split == "test"].groupby("tang").size().to_dict(),
                   "split_ratio_by_sessions": vids.groupby("split").phien.nunique().to_dict()}
    res["replay"] = {"t_inf_p50_ms": float(np.nanpercentile(ti_all, 50)), "t_inf_p95_ms": float(np.nanpercentile(ti_all, 95))}

    # ── quét τ, T_d trên validation ───────────────────────────────────────
    sel = {}
    vval, lval = vids[vids.split == "val"], lab[lab.split == "val"]
    sweep_rows = []
    if len(vval) and len(lval):
        for cname in ("C2", "C3", "C4", "C5"):
            taus = E["tau_grid"] if cname != "C4" else [F["tau"]]
            for td in E["td_grid_ms"]:
                for tau in taus:
                    al = _alerts(cfg, vval, cname, overlap_threshold=float(tau), intrusion_dwell_ms=int(td))
                    s = M.scores(M.match(lval, al, delta), hours.get("val", 0))
                    sweep_rows.append({"config": cname, "tau": tau, "Td_ms": td, **{k: s[k] for k in
                                       ("precision", "recall", "f1", "fa_per_h", "dup_per_tp")}})
        sw = pd.DataFrame(sweep_rows); sw.to_csv(out / "sweep_val.csv", index=False)
        for cname, g in sw.groupby("config"):
            if E.get("select", "f1") == "recall_at_fa":
                ok = g[g.fa_per_h <= float(E["max_fa_per_h"])]
                best = (ok if len(ok) else g).sort_values(["recall", "precision"], ascending=False).iloc[0]
            else:
                best = g.sort_values(["f1", "recall"], ascending=False).iloc[0]
            sel[cname] = {"tau": float(best.tau), "Td_ms": int(best.Td_ms)}
        _pr_figure(sw, sel, out / "fig6_pr.png")
    res["selected_on_val"] = sel

    # ── Bảng 6 trên test ─────────────────────────────────────────────────
    vt, lt = vids[vids.split == "test"], lab[lab.split == "test"]
    ht = hours.get("test", 0)
    all_ev = set(zip(lt.video, lt.event_id))
    t6, strata, hits = [], [], {}
    runs = [("C2_default", "C2", {})] + [(c, c, ({"overlap_threshold": sel[c]["tau"], "intrusion_dwell_ms": sel[c]["Td_ms"]}
                                                if c in sel else {})) for c in CONFIGS]
    for label_, cname, ov in runs:
        al = _alerts(cfg, vt, cname, repo=repo if label_ == "C2_default" else None, **ov)
        al.to_csv(out_dir(cfg, "alerts") / f"test_{label_}.csv", index=False)
        m = M.match(lt, al, delta); s = M.scores(m, ht); hits[label_] = m["hit"]
        ci = M.bootstrap_f1(lt, al, delta, int(E.get("bootstrap", 2000)), seed) if len(lt) else (np.nan, np.nan)
        t6.append({"config": label_, **{k: s[k] for k in ("TP", "FA", "DUP", "FN", "precision", "recall", "f1",
                   "precision_strict", "fa_per_h", "dup_per_tp", "rule_latency_p50", "rule_latency_p95")},
                   "precision_ci": s["precision_ci"], "recall_ci": s["recall_ci"], "f1_ci": ci, "params": ov or "mặc định"})
        for tang, g in lt.groupby("tang"):
            mm = M.match(g, al, delta)
            strata.append({"config": label_, "tang": tang, "n": len(g), "recall": mm["TP"] / len(g) if len(g) else np.nan,
                           "recall_ci": M.wilson(mm["TP"], len(g))})
        nt = neg[neg.video.isin(vt.video)]
        for tang, g in nt.groupby("tang"):
            per = [int(((al.video == r.video) & (al.t_alert_s >= r.t_start_s) & (al.t_alert_s <= r.t_end_s + delta)).sum())
                   for r in g.itertuples()]
            trig = sum(1 for x in per if x > 0)
            strata.append({"config": label_, "tang": f"{tang} (âm tính)", "n": len(g),
                           "neg_trigger_rate": trig / len(g) if len(g) else np.nan, "neg_trigger_ci": M.wilson(trig, len(g)),
                           "alerts": int(sum(per))})
    T6 = pd.DataFrame(t6); T6.to_csv(out / "table6.csv", index=False)
    pd.DataFrame(strata).to_csv(out / "table6_strata.csv", index=False)
    res["table6"] = T6.to_dict(orient="records"); res["strata"] = strata

    # ── McNemar + Holm ────────────────────────────────────────────────────
    pairs = [("C2", "C3"), ("C2", "C4"), ("C2", "C5"), ("C1", "C2")]
    mc = {}
    for a, b in pairs:
        if a in hits and b in hits:
            n01, n10, st, pv = M.mcnemar(hits[a], hits[b], all_ev)
            mc[f"{a} vs {b}"] = {"n01_only_" + b: n01, "n10_only_" + a: n10, "chi2": st, "p": pv}
    adj = M.holm({k: v["p"] for k, v in mc.items()})
    for k in mc:
        mc[k]["p_holm"] = adj[k]
    pd.DataFrame(mc).T.to_csv(out / "mcnemar.csv"); res["mcnemar"] = mc

    # ── DEFF, cỡ mẫu ─────────────────────────────────────────────────────
    d = M.icc_deff(lt, hits.get("C2", set())) if len(lt) else {}
    d["n_needed_e005"] = M.sample_size(0.9, 0.05, deff=d.get("deff", 1) if d.get("deff") == d.get("deff") else 1)
    d["n_needed_e007"] = M.sample_size(0.9, 0.07, deff=d.get("deff", 1) if d.get("deff") == d.get("deff") else 1)
    d["n_test_events"] = int(len(lt)); d["hours_test"] = ht
    res["sample"] = d

    # ── a, b, σ, λ_FA dự báo ─────────────────────────────────────────────
    fl = []
    for f in (out_dir(cfg, "flags")).glob("*.csv.gz"):
        fl.append(pd.read_csv(f))
    if fl:
        flags = pd.concat(fl)
        a, b, n = M.markov_ab(M.outside_sequences(flags, lab, "s_overlap"))
        K = max(F["N"], math.ceil(F["Td_ms"] / 1000 * F["f"] - 1e-9) + 1)
        pi0 = (1 - b) / (1 - b + a) if (1 - b + a) else float("nan")
        lam = 3600 * F["f"] * pi0 * a * b ** (K - 1)
        res["noise"] = {"a": a, "b": b, "transitions": n, "K": K, "lambda_FA_markov_per_h": lam,
                        "note": "λ theo (6) mô tả biến thể C3; so với FA/giờ đo được của C3 và C2 ở Bảng 6"}
        res["id_switch"] = M.id_switch_rate(flags, lab, "s_overlap")
        q_rows = []
        for e in lab.itertuples():
            Fe = flags[(flags.video == e.video) & (flags.t >= e.t_start_s) & (flags.t <= e.t_end_s)]
            if len(Fe):
                per_k = Fe.groupby("k").s_overlap.max()
                q_rows.append(1 - per_k.mean())
        res["q_miss_per_frame"] = float(np.mean(q_rows)) if q_rows else float("nan")

    # ── chạy thật ────────────────────────────────────────────────────────
    live_dir = out_dir(cfg, "live")
    if (live_dir / "frames_summary.csv").exists():
        fs = pd.read_csv(live_dir / "frames_summary.csv")
        res["live_frames"] = fs.to_dict(orient="records")
    if (live_dir / "events_db.csv").exists():
        ev = pd.read_csv(live_dir / "events_db.csv")
        res["live_events"] = {"n_events": int(len(ev)),
                              "evidence_ok_rate": float(ev.evidence_ok.mean()) if len(ev) else float("nan"),
                              "telegram_photo_ok_rate": float(ev.photo_ok.fillna(False).astype(bool).mean()) if len(ev) else float("nan"),
                              "telegram_fallback_text": int(ev.photo_fallback.fillna(False).astype(bool).sum()),
                              "telegram_failed": int((ev.status == "FAILED").sum()),
                              "t_api_p50_s": float(ev.t_api_s.quantile(.5)), "t_api_p95_s": float(ev.t_api_s.quantile(.95)),
                              "t_notify_p50_s": float(ev.t_notify_s.quantile(.5)), "t_notify_p95_s": float(ev.t_notify_s.quantile(.95)),
                              "top_errors": ev.error.dropna().value_counts().head(5).to_dict() if "error" in ev else {}}
    if (live_dir / "latency.csv").exists():
        lt_ = pd.read_csv(live_dir / "latency.csv")
        tp = lt_[lt_.kind == "TP"]
        res["live_latency"] = {"n_tp": int(len(tp)),
                               "L_detect_p50_s": float(tp.L_detect_s.quantile(.5)), "L_detect_p95_s": float(tp.L_detect_s.quantile(.95)),
                               "L_core_p50_s": float(tp.L_core_s.quantile(.5)), "L_core_p95_s": float(tp.L_core_s.quantile(.95)),
                               "e2e_p50_s": float((tp.L_core_s + tp.t_notify_s).quantile(.5)),
                               "e2e_p95_s": float((tp.L_core_s + tp.t_notify_s).quantile(.95))}

    # ── Bảng 7 ───────────────────────────────────────────────────────────
    sc = cfg["live"].get("scale_csv")
    if sc and p(cfg, sc).exists():
        res["table7"] = _table7(cfg, pd.read_csv(p(cfg, sc)), out)

    # ── gợi ý tham số cho vfr.py ─────────────────────────────────────────
    if res.get("live_frames"):
        lf = pd.DataFrame(res["live_frames"])
        res["vfr_params"] = {"DROP_LIST_add": round(float(lf.drop_rate.mean()), 3),
                             "JIT_s": round(float(lf.jitter_ms.mean()) / 1000, 4),
                             "Q": round(res.get("q_miss_per_frame", float("nan")), 3),
                             "bursty_any_camera": bool(lf.bursty.any())}

    json.dump(res, open(out / "results.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)
    (out / "results.md").write_text(_markdown(res), encoding="utf-8")
    print(f"[report] xong → {out}/results.md")
    return res


def _table7(cfg, sc: pd.DataFrame, out: Path) -> list:
    """scale.csv: tag,cameras,start_epoch,end_epoch (một dòng cho mỗi lần chạy ở một mức số camera)."""
    from .live import summarize_hook
    rows = []
    for r in sc.itertuples():
        hs = summarize_hook(cfg, r.start_epoch, r.end_epoch, tag=str(r.tag))
        mon = out_dir(cfg, "monitor") / f"{r.tag}.csv"
        mm = pd.read_csv(mon) if mon.exists() else pd.DataFrame()
        rows.append({"tag": r.tag, "cameras": int(r.cameras),
                     "f_eff_per_camera": float(hs.f_eff.mean()) if len(hs) else float("nan"),
                     "drop_rate": float(hs.drop_rate.mean()) if len(hs) else float("nan"),
                     "t_inf_p95_ms": float(hs.t_inf_p95_ms.max()) if len(hs) else float("nan"),
                     "gpu_util_mean": float(mm.gpu_util_pct.mean()) if len(mm) else float("nan"),
                     "cpu_mean": float(mm.cpu_pct.mean()) if len(mm) else float("nan"),
                     "ram_max_gb": float(mm.ram_used_gb.max()) if len(mm) else float("nan")})
    T7 = pd.DataFrame(rows).drop(columns=["tag"]).groupby("cameras").agg(["mean", "std"])
    T7.to_csv(out / "table7.csv")
    return pd.DataFrame(rows).to_dict(orient="records")


def _pr_figure(sw: pd.DataFrame, sel: dict, path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(6, 4))
    for c, mk in (("C2", "o"), ("C3", "s"), ("C5", "^")):
        g = sw[(sw.config == c)]
        if c in sel:
            g = g[g.Td_ms == sel[c]["Td_ms"]]
        g = g.sort_values("tau")
        if len(g):
            ax.plot(g.recall, g.precision, marker=mk, label=f"{c} (T_d={int(g.Td_ms.iloc[0])} ms)")
            for _, r in g.iterrows():
                ax.annotate(f"{r.tau:g}", (r.recall, r.precision), fontsize=7, xytext=(3, 3), textcoords="offset points")
    g4 = sw[sw.config == "C4"]
    if len(g4):
        ax.scatter(g4.recall, g4.precision, marker="x", color="k", label="C4 (điểm chân)")
    ax.set_xlabel("Recall"); ax.set_ylabel("Precision"); ax.grid(alpha=.3); ax.legend(fontsize=8)
    ax.set_title("Precision – recall theo τ (tập validation)", fontsize=10)
    fig.tight_layout(); fig.savefig(path, dpi=220); plt.close(fig)


def _markdown(r: dict) -> str:
    L = ["# Kết quả thực nghiệm – điền vào bản thảo 03d", "",
         "Số thập phân dùng dấu phẩy. '—' = chưa có dữ liệu cho mục này.", ""]
    c = r["config"]; d = r.get("data", {})
    L += ["## 5.2 – Cấu hình khi đo", f"τ = {_fmt(c['tau'],2)}, N = {c['N']}, T_d = {c['Td_ms']/1000:g} s, "
          f"T_c = {c['Tc_ms']/1000:g} s, M = {c['M']}, f = {_fmt(float(c['f']),1)} khung/giây; δ = {r['delta_s']:g} s", ""]
    L += ["## 7.1 – Dữ liệu", f"- Vị trí camera: {d.get('cameras')}; phiên quay: {d.get('sessions')}; video: {d.get('videos')}",
          f"- Giờ video: {_fmt(d.get('hours_total'),2)} (theo tập: {', '.join(f'{k} {_fmt(v,2)}' for k, v in d.get('hours_by_split', {}).items())})",
          f"- Sự kiện theo tập: {d.get('events_by_split')}; theo tầng (test): {d.get('events_by_stratum_test')}",
          f"- Số phiên theo tập (tỷ lệ chia): {d.get('split_ratio_by_sessions')}",
          "- Hệ số κ: chạy `python -m mai_bench kappa -c config.yaml --a A --b B`", ""]
    s = r.get("sample", {})
    L += ["## 7.5 – Cỡ mẫu", f"- Sự kiện test: {s.get('n_test_events')}; giờ video test: {_fmt(s.get('hours_test'),2)}",
          f"- m = {_fmt(s.get('m'),2)}, ρ = {_fmt(s.get('rho'),3)}, DEFF = {_fmt(s.get('deff'),2)}",
          f"- Cỡ mẫu cần (recall 0,9): e = 0,05 → {s.get('n_needed_e005')} sự kiện; e = 0,07 → {s.get('n_needed_e007')} sự kiện", ""]
    L += ["## 7.6 – Tham số chọn trên validation", *[f"- {k}: τ = {_fmt(v['tau'],2)}, T_d = {v['Td_ms']} ms" for k, v in r.get("selected_on_val", {}).items()], ""]
    L += ["## Bảng 6 – Kết quả cấp sự kiện (test)", "",
          "| Cấu hình | Precision [KTC 95%] | Recall [KTC 95%] | F1 [KTC 95%] | FA/giờ | DUP/TP | Trễ quy tắc p50/p95 (s) |",
          "|---|---|---|---|---|---|---|"]
    for t in r.get("table6", []):
        L.append(f"| {t['config']} | {_fmt(t['precision'])} {_fmt(t['precision_ci'])} | {_fmt(t['recall'])} {_fmt(t['recall_ci'])} | "
                 f"{_fmt(t['f1'])} {_fmt(t['f1_ci'])} | {_fmt(t['fa_per_h'],2)} | {_fmt(t['dup_per_tp'],2)} | "
                 f"{_fmt(t['rule_latency_p50'],2)} / {_fmt(t['rule_latency_p95'],2)} |")
    L += ["", "Cột L_core của Bảng 6 trong bài = trễ quy tắc + t_inf + t_api (đo khi chạy thật, xem mục độ trễ bên dưới).",
          "C2_default = cấu hình đang triển khai; C2–C5 = tham số chọn trên validation.", ""]
    L += ["## Mục 8 – Kết quả theo tầng", "", "| Cấu hình | Tầng | n | Recall [KTC] (xâm nhập) / tỷ lệ đoạn âm tính bị báo động [KTC] |", "|---|---|---|---|"]
    for t in r.get("strata", []):
        val = (f"{_fmt(t.get('recall'))} {_fmt(t.get('recall_ci'))}" if "recall" in t else
               f"tỷ lệ đoạn bị báo động = {_fmt(t.get('neg_trigger_rate'))} {_fmt(t.get('neg_trigger_ci'))} ({t.get('alerts')} cảnh báo)")
        L.append(f"| {t['config']} | {t['tang']} | {t['n']} | {val} |")
    L += ["", "## Mục 8 – McNemar (hiệu chỉnh Holm)"]
    for k, v in r.get("mcnemar", {}).items():
        L.append(f"- {k}: χ² = {_fmt(v['chi2'],3)}, p = {_fmt(v['p'],4)}, p_Holm = {_fmt(v['p_holm'],4)}")
    rp = r.get("replay", {}); le = r.get("live_events", {}); ll = r.get("live_latency", {})
    L += ["", "## Tính chất 2 / 6.4 – Độ trễ",
          f"- t_inf (replay): p50 = {_fmt(rp.get('t_inf_p50_ms'),1)} ms, p95 = {_fmt(rp.get('t_inf_p95_ms'),1)} ms",
          f"- t_api (chạy thật): p50 = {_fmt(le.get('t_api_p50_s'),3)} s, p95 = {_fmt(le.get('t_api_p95_s'),3)} s",
          f"- t_notify (Telegram): p50 = {_fmt(le.get('t_notify_p50_s'),2)} s, p95 = {_fmt(le.get('t_notify_p95_s'),2)} s",
          f"- L_core (chạy thật, {ll.get('n_tp','—')} sự kiện): p50 = {_fmt(ll.get('L_core_p50_s'),2)} s, p95 = {_fmt(ll.get('L_core_p95_s'),2)} s",
          f"- Đầu – cuối (L_core + t_notify): p50 = {_fmt(ll.get('e2e_p50_s'),2)} s, p95 = {_fmt(ll.get('e2e_p95_s'),2)} s", ""]
    L += ["## Mục 8 – Ảnh bằng chứng và Telegram",
          f"- Sự kiện: {le.get('n_events','—')}; có ảnh bằng chứng truy xuất được: {_fmt(le.get('evidence_ok_rate'),3)}",
          f"- Telegram nhận ảnh: {_fmt(le.get('telegram_photo_ok_rate'),3)}; rơi về văn bản: {le.get('telegram_fallback_text','—')}; thất bại: {le.get('telegram_failed','—')}",
          f"- Lỗi thường gặp: {le.get('top_errors','—')}", ""]
    n = r.get("noise", {}); i = r.get("id_switch", {})
    L += ["## 6.5 / 9.2 – Nhiễu và đổi định danh",
          f"- a = {_fmt(n.get('a'),4)}, b = {_fmt(n.get('b'),4)} ({n.get('transitions','—')} chuyển trạng thái); K = {n.get('K','—')}",
          f"- λ_FA dự báo theo (6): {_fmt(n.get('lambda_FA_markov_per_h'),3)} lần/giờ (so với FA/giờ của C3 ở Bảng 6)",
          f"- σ = {_fmt(i.get('sigma'),5)} lần/khung ({i.get('switches','—')} lần đổi / {i.get('frames','—')} khung, {i.get('events','—')} sự kiện 1 người)",
          f"- q (bỏ sót mỗi khung trong sự kiện): {_fmt(r.get('q_miss_per_frame'),3)}", ""]
    if r.get("live_frames"):
        L += ["## 4.1 / 6.7 – Tốc độ khung khi chạy thật", "", "| Camera | f' | Rơi khung | Dao động (ms) | burst (độc lập ≈) | t_inf p95 (ms) |", "|---|---|---|---|---|---|"]
        for t in r["live_frames"]:
            L.append(f"| {t['camera_id']} | {_fmt(t.get('f_eff'),2)} | {_fmt(t.get('drop_rate'),3)} | {_fmt(t.get('jitter_ms'),1)} | "
                     f"{_fmt(t.get('burst'),2)} ({_fmt(t.get('burst_if_independent'),2)}) | {_fmt(t.get('t_inf_p95_ms'),1)} |")
        v = r.get("vfr_params", {})
        L += ["", f"Tham số cho vfr.py: thêm d = {v.get('DROP_LIST_add')} vào DROP_LIST; JIT = {v.get('JIT_s')}; Q = {v.get('Q')}; "
              f"rơi khung theo chuỗi: {'CÓ – xem notes.md 3.4' if v.get('bursty_any_camera') else 'không'}", ""]
    if r.get("table7"):
        L += ["## Bảng 7 – Khả năng mở rộng", "", "| Mức | Camera | f'/camera | Rơi khung | GPU % | CPU % | RAM max (GB) | t_inf p95 (ms) |",
              "|---|---|---|---|---|---|---|---|"]
        for t in r["table7"]:
            L.append(f"| {t['tag']} | {t['cameras']} | {_fmt(t['f_eff_per_camera'],2)} | {_fmt(t['drop_rate'],3)} | {_fmt(t['gpu_util_mean'],1)} | "
                     f"{_fmt(t['cpu_mean'],1)} | {_fmt(t['ram_max_gb'],2)} | {_fmt(t['t_inf_p95_ms'],1)} |")
        L += ["", "Cột L_core p95 của Bảng 7: chỉ có khi các lần chạy mở rộng cũng được ghi hình và gán nhãn (latency.csv).", ""]
    return "\n".join(L) + "\n"
