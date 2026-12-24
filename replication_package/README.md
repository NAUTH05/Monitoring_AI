# Replication Package — Formal Modeling and Simulation Analysis of Region-Based Intrusion Rules in Camera Monitoring Systems

Gói mã nguồn tái lập cho bài báo:  
**"Mô hình hóa và mô phỏng quy tắc cảnh báo xâm nhập theo vùng trong giám sát camera"**  
*(Formal Modeling and Simulation Analysis of Region-Based Intrusion Rules in Camera Monitoring Systems)*  
Tác giả: Nguyễn Đoàn Gia Thuận — Khoa Công nghệ thông tin, Trường Đại học Lạc Hồng, Việt Nam

---

## 1. Cấu trúc thư mục / Directory Structure

```text
replication_package/
├── README.md                        # Hướng dẫn tái lập (tệp này)
├── LICENSE                          # Giấy phép MIT
├── requirements.txt                 # Thư viện Python tối thiểu
├── sim_4b_revised.py                # Bộ giải DTMC chính xác + mô phỏng MC 20 hạt giống (E1–E7) + vẽ Hình 3–5
├── prism/
│   ├── intrusion_fsm.pm             # Đặc tả hình thức DTMC cho PRISM 4.8+ (C2, C3, C3(g), C2(N))
│   └── intrusion_fsm.props          # Thuộc tính phần thưởng dừng R{"alerts_per_hour"}=? [ S ]
├── tests/
│   └── test_fsm_equivalence.py      # Kiểm thử vi sai (100.000 khung): FSM nguyên, DTMC, ngữ nghĩa PRISM, C2(N=6) ≡ C3 (mục 2.2)
└── results/
    ├── results_4b_revised.json      # Toàn bộ số liệu định lượng E1–E7 (20 seed × 100 giờ = 2.000 giờ)
    ├── fig3_fa_dtmc.png             # Hình 3 (300 DPI)
    ├── fig4_pareto_fa_recall.png    # Hình 4 (300 DPI)
    └── fig5_geom_sensitivity.png    # Hình 5 (300 DPI, 3 bảng: che khuất, H × θ, H × τ)
```

---

## 2. Yêu cầu môi trường / Requirements

- **Python 3.12+** (đã kiểm thử với Python 3.12.16, `numpy`, `scipy`, `matplotlib`).
- *(Tùy chọn)* **PRISM Model Checker 4.8+** nếu muốn chạy kiểm chứng độc lập tệp `prism/intrusion_fsm.pm`.

Cài đặt thư viện Python:

```bash
pip install -r requirements.txt
```

---

## 3. Hướng dẫn tái lập kết quả / Reproduction Instructions

### Bước 1: Chạy kiểm thử vi sai tương đương FSM (0 sai lệch trên 100.000 khung)

```bash
python tests/test_fsm_equivalence.py
```

Kết quả kỳ vọng: `[PASS] All differential equivalence tests passed over 100,000 frames (0 mismatches)!`

### Bước 2: Chạy lại toàn bộ DTMC chính xác, mô phỏng 20 hạt giống (2.000 giờ) và sinh Hình 3–5

```bash
python sim_4b_revised.py --out-dir results
```

- Thời gian chạy dự kiến: ~30–45 giây trên CPU đa nhân thông thường.
- Dấu thời gian: số nguyên mili-giây (`DT_MS = 200`, `TD_MS = 1000`, `TC_MS = 5000`).
- Hạt giống cố định: 20 hạt giống độc lập cho C2 (`20261204..20261223`) và 20 hạt giống độc lập cho C3 (`20262204..20262223`), mỗi hạt giống 100 giờ = **2.000 giờ** cho mỗi mốc `b`.

### Bước 3 *(Tùy chọn)*: Kiểm chứng độc lập trên PRISM Model Checker

```bash
# C2 (FSM hiện tại, G = 4 -> 640 trạng thái khả đạt; kết quả chính xác: 2.91708057 FA/giờ)
prism prism/intrusion_fsm.pm prism/intrusion_fsm.props -const a=0.02,b=0.30,N_MIN=3,G=4

# C3 (đặt lại dwell nghiêm ngặt, G = 0 -> 296 trạng thái khả đạt; kết quả chính xác: 0.84979278 FA/giờ)
prism prism/intrusion_fsm.pm prism/intrusion_fsm.props -const a=0.02,b=0.30,N_MIN=3,G=0

# Quét toàn dải b = 0.30..0.90 cho C2 và C3
prism prism/intrusion_fsm.pm prism/intrusion_fsm.props -const a=0.02,b=0.30:0.10:0.90,N_MIN=3,G=4
prism prism/intrusion_fsm.pm prism/intrusion_fsm.props -const a=0.02,b=0.30:0.10:0.90,N_MIN=3,G=0
```

---

## 4. Ánh xạ kết quả sang Bảng và Hình trong bài báo / Paper Mapping

| Thành phần trong bài báo | Khóa dữ liệu trong `results/results_4b_revised.json` | Tệp biểu đồ |
|---|---|---|
| Bảng 2, Hình 3 & Mục 3.1 (FA/giờ DTMC vs. MC 20 hạt giống, Độc lập $\pi_1$) | `E1` | `results/fig3_fa_dtmc.png` |
| Mục 2.2 (C2 với N = 6 so với C3, bốn mức b: 0,30; 0,50; 0,70; 0,90) | `C2_N6_eq_C3_check` | – |
| Bảng 3 & Mục 3.2 (Recall theo $D \times q$) | `E2_q`, `E2_independent` | – |
| Bảng 4, Hình 4 & Mục 3.2 (Đường biên Pareto $C3(g)$ vs. $C2(N)$) | `E2b_pareto` | `results/fig4_pareto_fa_recall.png` |
| Mục 3.2 (Độ trễ p50, p95, min) | `E3` | – |
| Bảng 5 & Mục 3.3 (Đổi định danh) | `E4` | – |
| Hình 5 & Mục 3.4 (Độ nhạy phối cảnh $H \times \theta$, $H \times \tau$, che chân) | `E5` | `results/fig5_geom_sensitivity.png` |
| Bảng 6 & Mục 3.5 (VFR & dung sai nửa khung) | `E6_vfr` | – |
| Mục 4 (Phân tích độ mạnh kiểm định 80% cho video nền) | `E7_power` | – |

**Ghi chú về `E5`:** bề rộng dải được dò theo bước 0,1 m. Dải báo nhầm ở cấu hình gốc là 3,1 m trong `base_fp_band_m` (lưới 90 × 90 điểm trên hộp) và 3,0 m trong các ma trận quét (lưới 75 × 75 điểm), do ngưỡng cắt nằm giữa 4,9 m và 5,0 m.

---

## 5. Giấy phép / License

Phát hành theo giấy phép MIT (xem tệp `LICENSE`). Mã nguồn hệ thống gốc Smart Monitoring AI tham chiếu tại `https://github.com/NAUTH05/Monitoring_AI`.
