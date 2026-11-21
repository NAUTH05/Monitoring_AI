-- Apply once with prisma db execute; this repository has no migration history.
BEGIN;
ALTER TABLE "telegram_delivery_logs" ADD COLUMN IF NOT EXISTS "media_outcome" TEXT;
ALTER TABLE "cameras" ADD COLUMN IF NOT EXISTS "monitoring_pauses" JSONB NOT NULL DEFAULT '[]';
UPDATE "cameras" SET "monitoring_pauses" = jsonb_build_array(jsonb_build_object('from', to_char("updated_at", 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'), 'to', NULL)) WHERE "is_active" = false AND "monitoring_pauses" = '[]'::jsonb;
COMMIT;
