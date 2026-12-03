# mai-bench – công cụ đo thực nghiệm cho Smart Monitoring AI

Bộ công cụ thu và tính **toàn bộ số liệu thực nghiệm** của bản thảo 03d (Mục 6.7, 7, 8, 9.2, Bảng 6, Bảng 7, Hình 5, Hình 6). Công cụ dùng được cho cả hệ thống đang chạy thật lẫn video đã ghi. Mọi chỉ số đều được xuất thành tệp `results.md`, trình bày theo đúng các mục cần điền trong bài.

> **Nguyên tắc thiết kế**
> - Phần tốn tài nguyên (YOLO + ByteTrack) chỉ chạy **một lần** cho mỗi video.
> - Các luật C0–C5, việc quét τ/T_d và các phép kiểm định chạy lại từ log trong vài giây đến vài phút, không cần GPU.
> - Máy trạng thái trong công cụ đã được kiểm thử **khớp tuyệt đối** với `IntrusionTracker` của repo (`tests/test_equivalence.py`, 34 ca).

> **Phạm vi sau khi đổi luật live:** C0–C5 và `replay` trong bộ này vẫn là thí nghiệm
> bbox/điểm chân ước lượng cũ, không phải luật đầu gối/cổ chân của runtime mới.
> `test_equivalence.py` xác nhận FSM/hình học cũ, không xác nhận toàn bộ pipeline
> pose. Không gọi kết quả C2 là độ chính xác của hệ thống pose hiện tại.

## 1. Cài đặt

```bash
cd mai-bench
pip install -r requirements.txt
# lệnh replay cần ultralytics: dùng ĐÚNG venv / phiên bản của ai-cam
# (vd .\.venv\Scripts\activate trong thư mục ai-cam)
python -m pytest tests -q        # kiểm tra công cụ khớp với code AI-Cam (đặt MAI_REPO=../Monitoring_AI)
```

**Chạy thử ngay với dữ liệu giả lập**, không cần camera hay GPU:

```bash
python tests/make_demo.py demo
python -m mai_bench check  -c demo/config.yaml
python -m mai_bench rules  -c demo/config.yaml
python -m mai_bench live   -c demo/config.yaml
python -m mai_bench collect -c demo/config.yaml --events-csv demo/runs/demo/live/events_db.csv
python -m mai_bench report -c demo/config.yaml
# mở demo/runs/demo/report/results.md
```

Số liệu demo là giả, chỉ dùng để làm quen với công cụ.

## 2. Tổng quan quy trình

```
                 ┌──────────── OFFLINE (video đã ghi, đo chất lượng phát hiện) ───────────┐
 record ──► video + frames.csv ──► label ──► labels.csv / negatives.csv
                     │                                   │
                     └──► replay (YOLO+ByteTrack @ f) ──► detections ──► rules C0–C5 ──► report
                 └────────────────────────────────────────────────────────────────────────┘
                 ┌──────────── LIVE (hệ thống thật, đo độ trễ / tốc độ / tài nguyên) ─────┐
 AI-Cam + patch hook ──► hook_logs ──► live          (f', rơi khung, dao động, t_inf)
 Backend PostgreSQL + log pm2 ──► collect            (t_api, t_notify, ảnh bằng chứng, Telegram)
 monitor (CPU/RAM/GPU) + scale.csv ──► report        (Bảng 7)
                 └────────────────────────────────────────────────────────────────────────┘
```

| Lệnh | Việc | Số liệu cho bài |
|---|---|---|
| `record` | Ghi video từ RTSP/webcam kèm giờ thực từng khung | Đầu vào cho gán nhãn, độ trễ đầu – cuối |
| `label`, `kappa` | Gán nhãn sự kiện, đoạn âm tính; tính κ | 7.1 |
| `replay` | YOLO + ByteTrack lấy mẫu đúng f, dùng thời gian video | t_inf (Tính chất 2) |
| `rules` | Sinh cảnh báo C0–C5 | Bảng 5, 6 |
| `live` | Phân tích log hook khi chạy thật | 4.1, 6.7, Bảng 7 |
| `collect` | Lấy sự kiện, Telegram, bằng chứng từ backend | Tính chất 2, Mục 8 |
| `monitor` | Ghi CPU/RAM/GPU | Bảng 7 |
| `snapshot` | Ảnh hiện trường đã làm mờ mặt | Hình 5 |
| `report` | Tính mọi chỉ số, kiểm định; xuất bảng, hình | Bảng 6, 7; Hình 6; 6.5; 7.5; 7.6; 9.2 |
| `check` | Kiểm tra cấu hình và dữ liệu | – |

## 3. Chuẩn bị

1. **Cấu hình:** chép `config.example.yaml` thành `config.yaml`. Khối `fsm:` phải khớp `ai-cam/.env` của máy triển khai.
2. **ROI:** mỗi camera một tệp `data/roi/<cam>.json`, có cùng định dạng với `roiPolygon` trong ứng dụng (`[{"x":..,"y":..}]`, toạ độ chuẩn hoá). Lấy từ giao diện quản trị hoặc bảng `camera_modules.config` trong cơ sở dữ liệu.
3. **Vạch băng dính:** dán băng dính màu theo đúng biên ROI trên sàn, để người gán nhãn quyết định theo vị trí vật lý.
4. **`data/videos.csv`:** mỗi video một dòng.

```
video,phien,split,camera_id,roi_file,frames_csv
cam01_P01.mp4,P01,val,<uuid camera trong DB>,data/roi/cam01.json,data/videos/cam01_P01.frames.csv
```

   - `split` nhận một trong các giá trị `train`/`val`/`test`, chia **theo phiên**. Lệnh `check` báo lỗi nếu một phiên nằm ở hai tập.
   - `camera_id` là id camera trong bảng `cameras`, dùng để ghép với sự kiện trong cơ sở dữ liệu.
   - `frames_csv` chỉ cần cho các phiên dùng để đo độ trễ khi chạy thật.

## 4. Đo offline: chất lượng phát hiện (Bảng 6, Hình 6)

```bash
# 1) ghi video (nên quay nhiều phiên ngắn, ≥ 25% sự kiện có chân bị che)
python -m mai_bench record --src rtsp://user:pass@cam01/stream --out data/videos/cam01_P01.mp4 --minutes 30
# 2) gán nhãn (2 người gán nhãn, mỗi người một --annotator, trên ít nhất 20% số video)
python -m mai_bench label -c config.yaml --video cam01_P01.mp4 --annotator A
python -m mai_bench label -c config.yaml --video cam01_P01.mp4 --annotator B
python -m mai_bench kappa -c config.yaml --a A --b B          # yêu cầu κ ≥ 0,8
#    sau khi thống nhất, chép bản cuối thành data/labels.csv và data/negatives.csv
# 3) kiểm tra dữ liệu
python -m mai_bench check -c config.yaml
# 4) chạy mô hình (GPU, 1 lần / video)
python -m mai_bench replay -c config.yaml
# 5) luật C0–C5 + báo cáo
python -m mai_bench rules  -c config.yaml --repo ../Monitoring_AI
python -m mai_bench report -c config.yaml --repo ../Monitoring_AI
```

**Lưu ý về `replay`:** lệnh này lấy mẫu khung theo `fsm.f` dựa trên **dấu thời gian của video**, và FSM dùng thời gian video. Vì vậy kết quả không phụ thuộc tốc độ của máy đánh giá. Đây là chỗ khác với `scripts/evaluate_person_detector.py` trong repo: script đó xử lý mọi khung và tính thời gian theo đồng hồ máy (xem notes.md, mục 2.5).

## 5. Đo khi chạy thật (độ trễ, tốc độ khung, Telegram, Bảng 7)

**Bước 1 – bật hook ghi log trong AI-Cam.** Bước này chỉ cần làm một lần, và có thể gỡ bằng `git apply -R`.

```bash
cd ../Monitoring_AI
git apply ../mai-bench/patches/camera_worker.patch
# trong môi trường chạy AI-Cam:
set PYTHONPATH=<đường dẫn>\mai-bench          (Windows)   |  export PYTHONPATH=<đường dẫn>/mai-bench
set MAI_BENCH_LOG_DIR=D:\mai_logs                         |  export MAI_BENCH_LOG_DIR=/data/mai_logs
# khởi động lại AI-Cam (pm2 restart ...)
```

Hook chỉ hoạt động khi biến `MAI_BENCH_LOG_DIR` được đặt. Nó ghi log qua một luồng riêng, không chặn suy luận. Mỗi camera tạo một tệp `.jsonl.gz` cho mỗi giờ.

**Bước 2 – phiên đo độ trễ đầu – cuối.**
- Trong lúc hệ thống chạy, dùng `record` để ghi hình từ cùng camera. Máy ghi hình phải được đồng bộ NTP với máy AI-Cam và máy backend.
- Diễn các kịch bản xâm nhập, sau đó gán nhãn video vừa ghi.
- Khai báo `frames_csv` cho video đó trong `videos.csv`.

**Bước 3 – thu dữ liệu.**

```bash
python -m mai_bench live    -c config.yaml                              # f', rơi khung, dao động, t_inf
python -m mai_bench collect -c config.yaml --since 2026-12-01T08:00:00Z --until 2026-12-01T12:00:00Z
```

Lệnh `collect` đọc các bảng `events`, `telegram_delivery_logs` và `evidence` từ PostgreSQL (theo `live.db_url`). Lệnh này còn đọc log pm2 của backend (`live.backend_logs`), vì khi gửi ảnh thất bại, backend tự gửi lại bằng văn bản nhưng vẫn ghi trạng thái `SENT`. Chỉ trong log mới có dòng `sendPhoto failed for delivery <id>` để nhận ra trường hợp này.

**Bước 4 – Bảng 7 (khả năng mở rộng).** Với mỗi mức số camera (1, 2, 4, 8):
- bật đúng số camera đó trong giao diện;
- chạy `python -m mai_bench monitor -c config.yaml --tag cams4` trong 10 phút, lặp lại 5 lần;
- ghi thời điểm bắt đầu và kết thúc (epoch) của từng lần vào `data/scale.csv`:

```
tag,cameras,start_epoch,end_epoch
cams4_r1,4,1764583200,1764583800
```

Lệnh `report` sẽ ghép log hook và log monitor theo từng khoảng thời gian này.

## 6. Kết quả

Kết quả nằm trong thư mục `runs/<exp>/report/`:

| Tệp | Nội dung |
|---|---|
| `results.md` | **Tra cứu nhanh: mục trong bài → giá trị để điền** |
| `results.json` | Mọi giá trị, dạng máy đọc được |
| `table6.csv`, `table6_strata.csv` | Bảng 6 và kết quả theo tầng (KTC Wilson, F1 bootstrap theo phiên) |
| `mcnemar.csv` | Kiểm định McNemar, p hiệu chỉnh Holm |
| `sweep_val.csv`, `fig6_pr.png` | Quét τ × T_d trên validation; Hình 6 |
| `table7.csv` | Bảng 7 (trung bình ± độ lệch chuẩn theo số camera) |
| `../live/latency.csv`, `events_db.csv` | Độ trễ từng sự kiện; giao nhận Telegram |

**Ý nghĩa các nhãn cấu hình trong `results.md`:**
- `C2_default` là baseline **bbox lịch sử**, chạy bằng `IntrusionTracker` thật của repo khi có `--repo`; không đại diện cho luật pose live.
- C2–C5 dùng tham số τ, T_d chọn trên tập validation.

**Các mục `results.md` chưa tự điền được:**
- **κ:** lấy từ lệnh `kappa`.
- **Thông số hình học camera:** đo tại hiện trường, rồi tính lại bằng `sim.py` (notes.md 3.2).
- **Hình 5:** tạo bằng `snapshot`, sau đó **kiểm tra bằng mắt** rằng mặt đã được làm mờ đủ.

## 7. Giới hạn đã biết

- **Ước lượng σ (đổi định danh):** chỉ dùng các sự kiện một người (`so_nguoi = 1`).
- **Tham số nhiễu a, b:** ước lượng từ các khung nằm ngoài mọi khoảng nhãn ±1 s. Nếu video có người vào ROI mà không được gán nhãn, a và b sẽ bị lệch, nên cần gán nhãn đầy đủ.
- **`live_latency`:** giả định ba đồng hồ (máy ghi hình, AI-Cam, backend) đã đồng bộ NTP. Cần ghi lại độ lệch đồng hồ vào bài.
- **Cột L_core p95 của Bảng 7:** chỉ có khi các lần chạy mở rộng cũng được ghi hình và gán nhãn.
- **`snapshot`:** chỉ làm mờ phần trên 30% của mỗi hộp người. Ảnh vẫn phải được kiểm tra thủ công.
