export type CameraStatus = 'ONLINE' | 'OFFLINE' | 'ERROR';
export type EventType = 'INTRUSION' | 'FIRE' | 'SMOKE' | 'PPE' | 'FACE' | 'VEHICLE' | 'FLOOD' | 'TRAFFIC_VIOLATION';
export type AlertStatus = 'UNREAD' | 'READ' | 'ACKNOWLEDGED';
export type UserRole = 'Admin' | 'Manager' | 'Operator' | 'Viewer';

export interface Role {
  id: string;
  name: UserRole;
}

export interface User {
  id: string;
  username: string;
  email: string;
  roleId: string;
  role: Role;
  isActive: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface AiModule {
  id: string;
  name: string;
  code: string;
  description?: string;
  isActive: boolean;
  createdAt: string;
}

export interface CameraModule {
  id: string;
  cameraId: string;
  moduleId: string;
  isEnabled: boolean;
  config?: {
    roiPolygon?: Array<{ x: number; y: number }>;
    [key: string]: unknown;
  } | null;
  module: AiModule;
  createdAt: string;
}

export type StorageMeasurementStatus = 'ok' | 'unavailable' | 'calculating';

/** Measured media footprint of one camera. `bytes: null` means "not measured". */
export interface CameraStorageInfo {
  bytes: number | null;
  measurementStatus: StorageMeasurementStatus;
  calculatedAt: string | null;
  reason?: string | null;
}

export interface Camera {
  id: string;
  name: string;
  location: string;
  rtspUrl: string;
  subRtspUrl?: string;
  /** Managed go2rtc stream name (internal — auto-generated, e.g. cam_<id>). */
  streamName?: string;
  /** URL the AI runtime consumes (derived from the stream). */
  aiSourceUrl?: string;
  status: CameraStatus;
  /** Administrative activation (user on/off switch), independent of `status`. */
  isActive: boolean;
  /** Soft-delete marker. Deleted cameras are not listed. */
  deletedAt?: string | null;
  lastHeartbeat?: string;
  /** Configured resolution ("1280x720") or null when unknown. Never inferred. */
  resolution?: string | null;
  /** Measured storage. `bytes === null` ⇒ unavailable, not zero. */
  storage?: CameraStorageInfo;
  /** Backward-compatible scalar derived from measured bytes only. */
  storageGb?: number | null;
  createdAt: string;
  updatedAt: string;
  cameraModules?: CameraModule[];
  _count?: { events: number };
}

export interface Alert {
  id: string;
  eventId: string;
  status: AlertStatus;
  acknowledgedAt?: string;
  createdAt: string;
  event?: Event;
}

export type EvidenceType = 'IMAGE' | 'VIDEO';

export interface Evidence {
  id: string;
  eventId: string;
  type: EvidenceType;
  url: string;
  objectKey?: string;
  sequence: number;
  capturedAt: string;
  durationMs?: number;
  metadata?: Record<string, unknown>;
  createdAt: string;
}

export interface Event {
  id: string;
  cameraId: string;
  eventType: EventType;
  confidence: number;
  imageUrl?: string;
  videoUrl?: string;
  timestamp: string;
  isAlert: boolean;
  camera: { id: string; name: string; location: string };
  alert?: Alert;
  /** Evidence collection (ordered by sequence). An intrusion episode is ONE
   *  event that accumulates annotated snapshots plus an optional video. */
  evidence?: Evidence[];
  createdAt: string;
}

export interface ApiResponse<T> {
  success: boolean;
  data: T;
  message?: string;
}

export interface PaginatedResponse<T> {
  success: boolean;
  data: T[];
  meta: { total: number; page: number; limit: number };
  message?: string;
}

export interface DashboardStats {
  totalCameras: number;
  onlineCameras: number;
  offlineCameras: number;
  todayAlerts: number;
  weekAlerts: number;
  dailyStats: { date: string; count: number }[];
  topCameras: { cameraId: string; cameraName: string; count: number }[];
}

export interface SystemHealth {
  server: {
    status: string;
    uptime: string;
    cpuUsage: string;
    memUsage: string;
    totalMem: string;
    freeMem: string;
    nodeVersion: string;
    platform: string;
  };
  database: { status: string };
  timestamp: string;
}

export interface AuthUser {
  id: string;
  username: string;
  email: string;
  role: UserRole;
}

// ── AI Search ────────────────────────────────────────────────────────────────

export type AISearchMode =
  | "metadata_search"
  | "visual_search"
  | "hybrid_search"
  | "license_plate_search"
  | "event_count"
  | "event_statistics"
  | "evidence_lookup";

export type AISearchModeOption = "auto" | "metadata" | "visual" | "hybrid";

export interface AISearchFilters {
  eventType?: EventType;
  cameraName?: string;
  cameraLocation?: string;
  isAlert?: boolean;
  minConfidence?: number;
  maxConfidence?: number;
  startTime?: string;
  endTime?: string;
  timeLabel?: string;
  licensePlate?: string;
  vehicleType?: string;
  plateColor?: string;
  hasEvidence?: boolean;
}

export interface AISearchIntent {
  intent: AISearchMode;
  language: "vi" | "en";
  structuredFilters: AISearchFilters;
  visualQuery?: {
    description: string;
    requiresSemanticSearch: boolean;
    mediaType?: "image" | "video" | "any";
  };
  groupBy?: "camera" | "eventType" | "day" | "hour";
  sort: "relevance" | "newest" | "oldest";
  limit: number;
  reasoning?: string;
}

export interface AISearchAppliedFilter {
  field: string;
  label: string;
  value: string;
}

export interface AISearchWarning {
  code: string;
  message: string;
}

export interface AISearchGroup {
  key: string;
  label: string;
  count: number;
}

export interface AISearchPlate {
  id: string;
  plateText: string | null;
  vehicleType: string | null;
  plateColor: string | null;
  confidence: number | null;
  eventTime: string;
  imageUrl: string | null;
  thumbnailUrl: string | null;
  cameraName: string | null;
  cameraLocation: string | null;
}

export interface AISearchResponse {
  query: string;
  /** How the question was understood: a real LLM, or the deterministic parser. */
  interpretedBy: "gemini" | "local" | "rules";
  llmReady: boolean;
  intent: AISearchIntent;
  mode: AISearchMode;
  total: number;
  returned: number;
  events: Event[];
  groups?: AISearchGroup[];
  plates?: AISearchPlate[];
  answer?: string;
  appliedFilters: AISearchAppliedFilter[];
  warnings: AISearchWarning[];
  semanticApplied: boolean;
  timingMs: number;
}

export interface AICapabilities {
  text: boolean;
  vision: boolean;
  embedding: boolean;
}

export interface AIProviderStatus {
  enabled: boolean;
  provider: "GEMINI" | "LOCAL";
  capabilities: AICapabilities;
  blockedReason?: string;
  visualIndexingEnabled: boolean;
  cloudVisionEnabled: boolean;
  indexingPaused: boolean;
  llmReady: boolean;
  updatedAt: string;
}

export interface AISettings {
  enabled: boolean;
  provider: "GEMINI" | "LOCAL";
  gemini: {
    hasApiKey: boolean;
    apiKeyMasked: string | null;
    textModel: string;
    visionModel: string | null;
    embeddingModel: string | null;
  };
  local: {
    endpoint: string;
    apiMode: "ollama" | "openai";
    hasApiKey: boolean;
    apiKeyMasked: string | null;
    textModel: string | null;
    visionModel: string | null;
    embeddingModel: string | null;
  };
  timeoutMs: number;
  visualIndexingEnabled: boolean;
  cloudVisionEnabled: boolean;
  indexingPaused: boolean;
  maxFramesPerVideo: number;
  frameIntervalMs: number;
  maxJobsPerRun: number;
  capabilities: AICapabilities;
  blockedReason?: string;
  encryptionConfigured: boolean;
  updatedAt: string;
}

export interface AIConnectionResult {
  ok: boolean;
  message: string;
  capabilities: AICapabilities;
  models?: string[];
  provider: "GEMINI" | "LOCAL";
  latencyMs?: number;
}

// ─────────────────────────────────────────────────────────────────────────────
// Telegram alert delivery (Settings → Telegram Bots)
// ─────────────────────────────────────────────────────────────────────────────

export type TelegramDeliveryStatus = 'PENDING' | 'PROCESSING' | 'SENT' | 'FAILED' | 'SKIPPED';

export interface TelegramBot {
  id: string;
  name: string;
  username: string | null;
  isEnabled: boolean;
  isVerified: boolean;
  lastVerifiedAt: string | null;
  lastError: string | null;
  createdAt: string;
  updatedAt: string;
  /** Masked preview only — the API never returns a real token. */
  tokenMasked: string;
  recipientCount: number;
  enabledRecipientCount: number;
  ruleCount: number;
}

export interface TelegramRecipient {
  id: string;
  botId: string;
  chatId: string;
  name: string;
  chatType: string | null;
  isEnabled: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface TelegramRule {
  eventType: EventType;
  isEnabled: boolean;
  minConfidence: number | null;
  configured: boolean;
}

export interface TelegramDeliveryLog {
  mediaOutcome?: 'PHOTO_SENT' | 'TEXT_ONLY_SENT' | 'PHOTO_PENDING' | 'PHOTO_FAILED' | null;
  id: string;
  botId: string;
  recipientId: string | null;
  eventId: string | null;
  status: TelegramDeliveryStatus;
  telegramMessageId: string | null;
  errorMessage: string | null;
  attemptCount: number;
  nextAttemptAt: string | null;
  sentAt: string | null;
  createdAt: string;
  bot?: { id: string; name: string } | null;
  recipient?: { id: string; name: string; chatId: string } | null;
  event?: { id: string; eventType: EventType; confidence: number; timestamp: string } | null;
}

export interface TelegramTestResult {
  target: string;
  chatId: string | null;
  ok: boolean;
  messageId?: string;
  error?: string;
}

export interface TelegramChatDiscovery {
  chatId: string;
  title: string;
  chatType: string;
  lastSeenAt: string;
  saved: boolean;
}

export interface TelegramStatus {
  configured: boolean;
  keySource: string | null;
}

// ─────────────────────────────────────────────────────────────────────────────
// Reports
// ─────────────────────────────────────────────────────────────────────────────

export interface DailyBucket {
  /** `YYYY-MM-DD` in the reporting timezone. */
  date: string;
  count: number;
  alerts: number;
}

export interface TypeBucket {
  type: string;
  count: number;
}

interface ReportTotals {
  totalEvents: number;
  totalAlerts: number;
  /** Percentage (0-100). */
  alertRate: number;
  timeZone: string;
}

export interface DailyReport extends ReportTotals {
  date: string;
  /** Legacy flat map kept for compatibility. */
  byType: Record<string, number>;
  byTypeList?: TypeBucket[];
  dailyData?: DailyBucket[];
  events?: Event[];
}

export interface WeeklyReport extends ReportTotals {
  startDate: string;
  endDate: string;
  dailyData: DailyBucket[];
  byType: TypeBucket[];
}

export interface MonthlyReport extends ReportTotals {
  year: number;
  month: number;
  startDate: string;
  endDate: string;
  dailyData: DailyBucket[];
  byType: TypeBucket[];
}

export interface EventStats {
  timeZone: string;
  today: string;
  filtered: { totalEvents: number; totalAlerts: number; avgConfidence: number; alertRate: number };
  todayScope: { totalEvents: number; totalAlerts: number };
  allTime: { totalEvents: number; totalAlerts: number };
}
