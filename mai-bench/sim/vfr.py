"""VFR: processed-frame timestamps with random drops + jitter; FSM dwell uses timestamps."""
import json, math
import numpy as np
rng = np.random.default_rng(7)
F, N, TD, TC, EXIT = 5.0, 3, 1.0, 5.0, 5   # AI_PROCESSING_FPS, MIN_INSIDE_FRAMES, DWELL (s), COOLDOWN (s), ROI_EXIT_FRAMES
DROP_LIST = [0.0, 0.2, 0.4, 0.6]           # các tỷ lệ rơi khung cần khảo sát (thêm giá trị d đo thực tế vào đây)
JIT = 0.02                                 # độ lệch chuẩn dao động thời gian khung (giây), thay bằng giá trị đo thực tế
Q = 0.1                                    # xác suất bỏ sót mỗi khung của bộ phát hiện

def fsm_first(obs, ts):
    state="OUT"; inside=0; outside=0; first=None
    for k,(o,t) in enumerate(zip(obs,ts)):
        if o:
            inside+=1; outside=0
            if state in ("OUT","EX"): state="ENT"; first=t
            if state=="ENT" and inside>=N and t-first>=TD-1e-9: return t
        else:
            outside+=1; inside=0
            if state=="ENT" and outside>=EXIT: state="EX"; first=None
    return None

def timestamps(T, d, jit):
    base = np.arange(0, T, 1/F)
    t = base + rng.normal(0, jit, base.size)
    keep = rng.random(base.size) >= d
    return np.sort(t[keep])

rows=[]
for d in DROP_LIST:
    lat=[]; rec15=0; rec20=0; trials=5000
    for _ in range(trials):
        on = rng.random()/F
        ts = timestamps(30, d, JIT); ts = ts[ts >= on]
        obs = rng.random(ts.size) >= Q
        r = fsm_first(obs, ts)
        if r is not None: lat.append(r - on)
        for D, key in ((1.5,"r15"),(2.0,"r20")):
            m = ts <= on + D
            obs2 = np.concatenate([obs[m], np.zeros(EXIT+2,bool)])
            ts2 = np.concatenate([ts[m], ts[m][-1:] + (np.arange(1,EXIT+3)/F) if m.any() else np.arange(1,EXIT+3)/F])
            if fsm_first(obs2, ts2) is not None:
                if key=="r15": rec15+=1
                else: rec20+=1
    lat=np.array(lat)
    rows.append({"drop":d, "f_eff":F*(1-d), "lat_p50":float(np.percentile(lat,50)), "lat_p95":float(np.percentile(lat,95)),
                 "recall_D1.5":rec15/trials, "recall_D2.0":rec20/trials})
# analytic N-binding threshold
res={"VFR":rows, "N_binding_below_fps": (N-1)/TD}
json.dump(res, open("vfr.json","w"), indent=1); print(json.dumps(res, indent=1))
