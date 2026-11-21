# Telegram evidence and camera activation verification

Implemented on `codex/telegram-evidence-camera-activation`, based on `a5901f2`. The checkout was clean and matched fetched `origin/main` before changes. No resets, upgrades, source deletions, or environment-file edits were performed. GitNexus tools were unavailable in this session; findings were verified against source and executable tests.

## Root cause and event flow

AI-Cam stores `<streamName>/<date>/<AI event UUID>/image_0001.jpg` before posting its event. `monitoring_api.media_url` normally constructs a backend `/api/aicam-media/` URL. Event ingestion persists that URL in Event and Evidence, then queues a Telegram delivery. Previously, the worker passed this URL to Telegram: Telegram tried to fetch localhost on its own network. The catch handler sent text and cleared the error while recording SENT. The formatter also explicitly passed null, suppressing its environment default. Captions over 1024 characters silently caused text-only delivery.

Camera activation was already implemented on the current main branch, including roles, confirmation, filters, translations, socket events, runtime discovery, and independent workers. It was functionally incomplete: ingestion allowed detections during administrative disable, direct AI configuration and server capture still allowed monitoring, LiveWall ignored activation, and player connections survived disable. Runtime polling ignored its configured interval and could repeatedly query the backend at frame-loop speed. A worker whose capture thread exceeded its shutdown join timeout could be replaced too early.

## Telegram behavior

The production worker reloads Event, ordered IMAGE evidence and camera storage ownership on each queue attempt. It prefers Event.imageUrl, then IMAGE entries, and maps only known media prefixes or configured media bases into storage keys. Object keys are checked for traversal, unsafe separators and ownership by camera ID/stream name. Local resolution checks canonical paths against trusted roots (including symlink escape), regular-file status, actual size, and JPEG/PNG signatures. Reads are bounded at 10 MiB. It never fetches an event-supplied origin.

Local deployments use AICAM_EVENTS_DIR, then AI_CAM_STORAGE_DIR, with repository/legacy storage defaults when neither is set. Separate hosts need the existing shared mount or MinIO bucket; an arbitrary remote AI filesystem is not assumed accessible. MinIO reads use only the configured endpoint/bucket, reject redirects, bound body size, use a timeout and optionally sign private-bucket GETs with SigV4. MINIO_ACCESS_KEY/MINIO_SECRET_KEY are read from the backend environment; no credentials were added to source.

The client accepts either the existing photo URL or a typed byte upload. Native FormData/Blob supplies the multipart boundary. JSON calls keep their existing transport. Responses are consumed, parsed and checked for a Telegram message ID; token redaction and API classifications are preserved. Normal alerts keep their HTML caption, Vietnamese time, camera/location/confidence, IDs and dashboard link. Oversized captions are shortened instead of dropping the image; an exceptionally long dashboard URL can be omitted from the compact fallback.

Queue statuses remain unchanged. Nullable media_outcome distinguishes PHOTO_SENT, PHOTO_PENDING, PHOTO_FAILED and TEXT_ONLY_SENT. SENT means a message was delivered, not necessarily a photo: a fallback retains PHOTO_FAILED, its safe error, and an explicit warning in the message. Both languages display media outcomes in Settings delivery history. Old rows remain unknown rather than being falsely backfilled as photo success.

Temporary media failures retry through the existing durable queue (three total attempts by default; 5/10-second backoff plus the worker polling interval). No text is sent until media retries finish, avoiding repeated original alerts. Permanent media failure falls back immediately. Telegram 429 retry_after is respected by the queue, and invalid credentials still disable the bot. Abandoned PROCESSING claims become eligible again after ten minutes. The existing unique target index and atomic claims remain intact.

As with any Telegram send API without a caller idempotency key, a process crash or lost response after Telegram accepted a message but before its database acknowledgement can cause an ambiguous retry. Atomic claims prevent ordinary concurrent duplicates; this change does not promise impossible exactly-once delivery across that external boundary.

## Camera behavior

Activation and ingestion lock the same camera row in short Prisma transactions, so requests have a defined ordering. Only isActive and additive monitoring pause metadata change on a toggle. Idempotent requests do not append duplicate pause records or emit duplicate activation changes. Pauses preserve recorded-time admission decisions across multiple rapid cycles and backend restarts. Results generated before disable remain admissible; timestamps within a disabled interval stay rejected even after re-enable. Deleted cameras and invalid/far-future times are rejected. Old naive UTC ISO timestamps remain compatible; the Python bridge now sends explicit UTC offsets. Event and primary IMAGE evidence are created together atomically.

Runtime-config continues to exclude disabled/deleted cameras. Direct AI config returns 409 while disabled. Server capture refuses new jobs for disabled registered streams. Heartbeats continue to update connectivity only. Existing historical event/evidence retrieval stays available.

StreamManager reconciles at the configured poll interval (default ten seconds). It stops only the affected worker, suppresses further inference ticks, preserves go2rtc definitions, and waits for an old capture thread to finish before starting its replacement. Other workers retain their identity. Re-enabling restores the same source, modules and ROI. This is eventual reconciliation at the next successful runtime poll, not an instantaneous physical camera power switch. Legacy AI_RUNTIME_CONFIG=false intentionally bypasses discovery and must not be used for dashboard-controlled monitoring.

The original Cameras toggle/filter/confirmation/permissions are reused. Pending activation disables duplicate controls. Socket changes refresh filtered camera lists. LiveWall consumes activation updates, and disabled CameraFeed unmounts both grid and HD players plus local recording. Disabled cameras remain visible with the existing translated inactive label. Reconnection refetches camera state to recover changes missed during backend downtime. Connectivity summaries remain connectivity summaries, independently of administrative activation.

## Database patch and preservation

This checkout has no Prisma migration history, so the change ships a reviewed, transactional, rerunnable SQL patch rather than introducing an incomplete migrate-deploy history:

`backend/prisma/patches/20261121_evidence_delivery_monitoring_pauses.sql`

It adds nullable TEXT media_outcome and non-null JSONB monitoring_pauses with an empty-array default. Existing disabled cameras receive an open pause beginning at their last known updated_at. Earlier disabled intervals cannot be reconstructed retroactively; new transitions are recorded precisely. The patch was applied successfully to the configured local database with:

```powershell
cd C:\Work\PROJECTS\monitoringAI\backend
npx prisma db execute --file prisma/patches/20261121_evidence_delivery_monitoring_pauses.sql --schema prisma/schema.prisma
```

Counts before and after were identical: 3 camera records, 15 events and 34 evidence records. LAPTOP and IP_CAMERA remained enabled. No camera source, ID, ROI, module assignment, evidence file, or historical event was removed. Existing SENT deliveries are not automatically resent.

## Verification results

| Executed command | Result |
| --- | --- |
| backend: npm test | 166 passed, 0 failed |
| backend: npm run build | Passed |
| backend: npx prisma validate | Passed |
| backend: npx prisma generate | Passed |
| frontend: npm test | 50 passed, 0 failed |
| frontend: npm run build | Passed; all 16 pages generated |
| frontend: npm run lint | Incomplete: existing project opens interactive ESLint configuration prompt; no config was changed |
| ai-cam: python -m pytest -q | 87 passed |
| ai-cam: python -m compileall -q app | Passed |
| git diff --check | Passed |

Regression coverage includes multipart bytes/caption/response parsing, localhost storage, missing/oversized/unsupported evidence, path and ownership rejection, symlink escape, configured MinIO signing, response consumption, timeout and token secrecy, late evidence after worker recreation, media outcome persistence, bounded text fallback, rate scheduling, long captions, toggle authorization/idempotency/deleted cameras/config preservation, recorded-time ingestion and disabled runtime config. Python tests cover polling, stop-before-replacement and repeated multi-camera cycles with ROI preservation. Telegram requests in tests are mocked; no real Telegram messages were sent.

A read-only check against the existing database and media resolved an actual LAPTOP intrusion snapshot (event 50a72638-a526-4252-aa0e-c4fe8935bedb) as a 156395-byte JPEG. The app, AI-Cam, go2rtc and MinIO were not listening locally; only PostgreSQL was available. Therefore real new-intrusion detection, physical stream shutdown/restart, browser interaction, private MinIO server acceptance and Telegram receipt remain unverified. No synthetic events were inserted into the user's database to simulate those outcomes.

## Windows deployment and remaining manual verification

The local SQL patch and builds are already complete. On another deployment, apply the SQL patch before starting the updated backend, then run Prisma generate and both builds using the commands above. Do not run db reset or force-reset. Start/restart backend from backend with npm start, frontend from frontend with npm start, and AI-Cam from the repository root with `.\ai-cam\scripts\run.ps1`. Preserve the existing go2rtc service/configuration.

For local media, make backend AICAM_EVENTS_DIR point to the directory written by AI_CAM_STORAGE_DIR. In separate containers mount that same directory at a backend-visible path, or configure the existing MinIO endpoint/bucket and optional read credentials. No public media URL, Cloudflare Tunnel, or new public endpoint is required. Keep AI_RUNTIME_CONFIG enabled. Preserve the existing Telegram encryption key, bot/recipient/rule setup and dashboard link configuration.

With services and hardware available: open /cameras as Admin/Manager; disable LAPTOP and confirm it remains listed after refresh. Within one runtime poll, check that only its worker stops and Live View shows inactive. Confirm history is accessible and IP_CAMERA continues. Re-enable LAPTOP and check the same ID/source/ROI/modules resume. Trigger a real intrusion and verify the new database Event/Evidence, stored JPEG, attached Telegram image/caption and PHOTO_SENT in Settings delivery history. Refresh both tabs and restart backend/AI-Cam to verify state recovery. Do not treat a SENT row with PHOTO_FAILED as a successful image test.

## Modified files

| File | Purpose |
| --- | --- |
| .gitignore | Track reviewed SQL patches while continuing to ignore database dumps |
| backend/.env.example | Document byte uploads, local/shared storage and private MinIO configuration |
| backend/prisma/schema.prisma | Add media outcome and persisted monitoring pause fields |
| backend/prisma/patches/20261121_evidence_delivery_monitoring_pauses.sql | Additive transactional schema patch and disabled-camera backfill |
| backend/src/services/camera-monitoring.ts | Recorded-time admission and pause transitions |
| backend/src/routes/cameras.ts | Serialize idempotent activation and block disabled direct AI config |
| backend/src/routes/events.ts | Serialize admission with activation; atomically store primary evidence; validate timestamps |
| backend/src/routes/capture.ts | Block new server capture jobs for disabled registered streams |
| backend/src/services/telegram/telegram.evidence.ts | Trusted local/MinIO evidence resolution and validation |
| backend/src/services/telegram/telegram.client.ts | Native multipart upload and strict send-response validation |
| backend/src/services/telegram/telegram.dispatcher.ts | Bounded media retries, safe fallback, outcomes, caption handling and queue rate limits |
| backend/src/services/telegram/telegram.formatter.ts | Restore environment default for media URL formatting |
| backend/src/services/telegram/telegram.types.ts | Upload, evidence, ownership and media-outcome domain types |
| backend/src/services/telegram/telegram.store.ts | Hydrate current evidence; persist outcomes; recover abandoned claims |
| backend/src/services/telegram/index.ts | Wire trusted resolver into production dispatcher |
| backend/tests/telegram.test.ts | Evidence transport, recovery, security and outcome regressions |
| backend/tests/helpers/telegram-harness.ts | Allow typed binary uploads in fake client |
| backend/tests/fixes.test.ts | Camera transition, config, permission and ingestion regressions |
| ai-cam/app/core/stream_manager.py | Honor polling interval and wait before worker replacement |
| ai-cam/app/core/camera_worker.py | Stop inference/capture scheduling and report shutdown completion |
| ai-cam/app/integrations/monitoring_api.py | Explicit UTC event timestamps |
| ai-cam/tests/test_stream_manager.py | Polling, independent cycles and incomplete-shutdown regressions |
| frontend/src/app/(dashboard)/cameras/page.tsx | Guard pending toggles; refresh filtered/reconnected state |
| frontend/src/components/cameras/CameraFeed.tsx | Disabled placeholder; release players and local recorder |
| frontend/src/components/live/LiveWall.tsx | Activation synchronization; prevent disabled capture requests |
| frontend/src/hooks/useSocket.ts | Optional reconnect callback for state recovery |
| frontend/src/components/settings/telegram/TelegramDeliveryLogs.tsx | Show persisted photo outcome |
| frontend/src/types/index.ts | Type media outcomes returned by the API |
| frontend/src/locales/en.json | English media-outcome labels |
| frontend/src/locales/vi.json | Vietnamese media-outcome labels |
| docs/telegram-evidence-camera-activation.md | Audit, verification, deployment and file-by-file report |
