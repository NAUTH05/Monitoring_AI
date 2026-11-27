"""Phân tích log khi chạy thật (từ hook) và thu dữ liệu backend (PostgreSQL + log).

Đầu ra (trong <out>/live/):
  frames_summary.csv : mỗi camera/phiên: f', d, jit, burst, t_inf p50/p95, số khung, bộ đệm rơi
  events_db.csv      : sự kiện trong DB + giao nhận Telegram + bằng chứng + có rơi về văn bản không
  latency.csv        : với các phiên đã gán nhãn có frames_csv: ghép sự kiện ↔ nhãn theo giờ thực
"""
from __future__ import annotations

import gzip
import json
import re
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from .common import labels, out_dir, p, videos
from .metrics import match


# ── 1. log khung khi chạy thật ────────────────────────────────────────────
def _read_hook(dirpath: Path, since: float | None, until: float | None):
    fr, ev = [], []
    for f in sorted(dirpath.glob("*.jsonl.gz")):
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if since and r["tw"] < since or until and r["tw"] > until:
                    continue
                (fr if r["type"] == "frame" else ev).append(r)
    return fr, ev


def frame_timing(tw: np.ndarray, f: float) -> dict:
    tw = np.sort(np.asarray(tw, float))
    if tw.size < 3:
        return {}
    dt = np.diff(tw)
    f_eff = 1.0 / dt.mean()
    k = np.maximum(1, np.round(dt * f))
    d = max(0.0, 1.0 - f_eff / f)
    jit = float(np.std(dt - k / f) / np.sqrt(2))
    burst = float(np.mean(k[k > 1])) if np.any(k > 1) else 1.0
    burst_indep = 1 + 1 / (1 - d) if d < 1 else float("inf")
    return {"frames": int(tw.size), "duration_s": float(tw[-1] - tw[0]), "f_eff": float(f_eff), "drop_rate": d,
            "jitter_ms": jit * 1000, "burst": burst, "burst_if_independent": burst_indep,
            "bursty": bool(burst > burst_indep + 0.5)}


def summarize_hook(cfg: dict, since=None, until=None, tag: str = "") -> pd.DataFrame:
    root = p(cfg, cfg["live"]["hook_log_dir"])
    f = float(cfg["fsm"]["f"])
    rows = []
    for cam in sorted(x for x in root.iterdir() if x.is_dir()):
        fr, ev = _read_hook(cam, since, until)
        if not fr:
            continue
        tw = np.array([r["tw"] for r in fr]); ti = np.array([r["ti"] for r in fr])
        row = {"camera_id": cam.name, "tag": tag, **frame_timing(tw, f),
               "t_inf_p50_ms": float(np.percentile(ti, 50)), "t_inf_p95_ms": float(np.percentile(ti, 95)),
               "events_hook": len(ev)}
        rows.append(row)
    df = pd.DataFrame(rows)
    df.to_csv(out_dir(cfg, "live") / f"frames_summary{('_' + tag) if tag else ''}.csv", index=False)
    return df


# ── 2. dữ liệu backend ────────────────────────────────────────────────────
SQL_EVENTS = """
SELECT e.id, e.camera_id, e.event_type, e.confidence, e.image_url, e.timestamp, e.created_at,
       (SELECT count(*) FROM evidence v WHERE v.event_id = e.id AND v.type::text = 'IMAGE') AS n_images,
       (SELECT count(*) FROM evidence v WHERE v.event_id = e.id) AS n_evidence
FROM events e
WHERE e.event_type::text = 'INTRUSION' AND e.timestamp BETWEEN %(since)s AND %(until)s
ORDER BY e.timestamp
"""
SQL_DELIV = """
SELECT d.id AS delivery_id, d.event_id, d.status::text AS status, d.sent_at, d.created_at AS queued_at,
       d.attempt_count, d.error_message
FROM telegram_delivery_logs d
WHERE d.event_id = ANY(%(ids)s)
"""
FALLBACK_RE = re.compile(r"sendPhoto failed for delivery ([0-9a-fA-F-]{36})")


def _utc(x):
    if pd.isna(x):
        return pd.NaT
    t = pd.Timestamp(x)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def _evidence_ok(url: str, storage_root: str | None) -> bool:
    if not url:
        return False
    try:
        if url.startswith("http"):
            req = urllib.request.Request(url, method="HEAD")
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status == 200 and int(r.headers.get("Content-Length", "1")) > 0
        if storage_root:
            f = Path(storage_root) / url.lstrip("/")
            return f.exists() and f.stat().st_size > 0
    except Exception:
        return False
    return False


def collect_db(cfg: dict, since: str, until: str) -> pd.DataFrame:
    import psycopg  # psycopg 3

    c = cfg["live"]
    with psycopg.connect(c["db_url"]) as conn:
        ev = pd.read_sql(SQL_EVENTS, conn, params={"since": since, "until": until})
        ids = ev.id.tolist()
        dl = pd.read_sql(SQL_DELIV, conn, params={"ids": ids}) if ids else pd.DataFrame(
            columns=["delivery_id", "event_id", "status", "sent_at", "queued_at", "attempt_count", "error_message"])
    fallback = set()
    for lp in c.get("backend_logs", []) or []:
        for f in sorted(Path(p(cfg, lp).parent).glob(Path(lp).name)):
            for line in open(f, encoding="utf-8", errors="ignore"):
                m = FALLBACK_RE.search(line)
                if m:
                    fallback.add(m.group(1))
    dl["photo_fallback"] = dl.delivery_id.isin(fallback)
    dl["photo_ok"] = (dl.status == "SENT") & ~dl.photo_fallback
    first = dl.sort_values("sent_at").groupby("event_id").agg(
        status=("status", "first"), sent_at=("sent_at", "first"), photo_ok=("photo_ok", "max"),
        photo_fallback=("photo_fallback", "max"), attempts=("attempt_count", "max"),
        error=("error_message", "first")).reset_index()
    df = ev.merge(first, left_on="id", right_on="event_id", how="left")
    for col in ("timestamp", "created_at", "sent_at"):
        df[col] = df[col].map(_utc)
    df["t_api_s"] = (df.created_at - df.timestamp).dt.total_seconds()
    df["t_notify_s"] = (df.sent_at - df.created_at).dt.total_seconds()
    root = c.get("storage_root")
    df["evidence_ok"] = [_evidence_ok(u, str(p(cfg, root)) if root else None) for u in df.image_url.fillna("")]
    df.to_csv(out_dir(cfg, "live") / "events_db.csv", index=False)
    if not fallback and c.get("backend_logs"):
        print("[collect] không tìm thấy dòng 'sendPhoto failed' trong log backend (có thể không có lỗi, hoặc sai đường dẫn log)")
    return df


def load_events_csv(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    for col in ("timestamp", "created_at", "sent_at"):
        df[col] = pd.to_datetime(df[col], utc=True, errors="coerce")
    return df


# ── 3. độ trễ đầu – cuối trên các phiên chạy thật có gán nhãn ────────────
def live_latency(cfg: dict, events: pd.DataFrame) -> pd.DataFrame:
    """Nhãn (giây video) → giờ thực qua frames_csv của recorder, rồi ghép với sự kiện DB."""
    vids = videos(cfg)
    if "frames_csv" not in vids.columns:
        return pd.DataFrame()
    lab = labels(cfg)
    rows, delta = [], float(cfg["eval"]["delta_s"])
    for _, v in vids.dropna(subset=["frames_csv"]).iterrows():
        fr = pd.read_csv(p(cfg, v.frames_csv))  # k,t_video_s,t_wall_epoch
        L = lab[lab.video == v.video].copy()
        if L.empty:
            continue
        to_wall = lambda t: float(np.interp(t, fr.t_video_s, fr.t_wall_epoch))
        L["t_start_s"] = L.t_start_s.map(to_wall); L["t_end_s"] = L.t_end_s.map(to_wall)
        lo, hi = fr.t_wall_epoch.min(), fr.t_wall_epoch.max()
        E = events[(events.camera_id == v.camera_id)].copy()
        E["t_alert_s"] = E.timestamp.map(lambda x: x.timestamp())
        E = E[(E.t_alert_s >= lo) & (E.t_alert_s <= hi + delta)]
        L["video"] = v.video; E["video"] = v.video
        m = match(L[["video", "event_id", "t_start_s", "t_end_s"]], E[["video", "t_alert_s"]], delta)
        for (vv, ta, kind) in m["kinds"]:
            e = E[E.t_alert_s == ta].iloc[0]
            row = {"video": vv, "kind": kind, "event_id_db": e.id, "t_alert": ta,
                   "t_api_s": e.t_api_s, "t_notify_s": e.t_notify_s}
            if kind == "TP":
                cand = L[(L.t_start_s <= ta) & (ta <= L.t_end_s + delta)]
                ts = cand.t_start_s.min()
                row.update({"t_enter": ts, "L_detect_s": ta - ts,
                            "L_core_s": (e.created_at.timestamp() - ts)})
            rows.append(row)
    df = pd.DataFrame(rows)
    df.to_csv(out_dir(cfg, "live") / "latency.csv", index=False)
    return df
