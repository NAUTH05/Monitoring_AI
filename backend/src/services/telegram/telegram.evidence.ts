import { promises as fs } from 'fs';
import path from 'path';
import { createHash, createHmac } from 'crypto';
import type { TelegramEventInfo, TelegramPhotoUpload } from './telegram.types';

export const MAX_PHOTO_BYTES = 10 * 1024 * 1024;
export class EvidenceError extends Error {
  constructor(readonly code: string, readonly retryable: boolean) {
    super(`Evidence: ${code}`);
  }
}

export function validatePhoto(data: Uint8Array, filename: string): TelegramPhotoUpload {
  if (!data.length) throw new EvidenceError('EMPTY', true);
  if (data.length > MAX_PHOTO_BYTES) throw new EvidenceError('TOO_LARGE', false);
  const b = Buffer.from(data);
  const jpeg = b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff;
  const png = b.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]));
  if (!jpeg && !png) throw new EvidenceError('UNSUPPORTED_FORMAT', false);
  return { data, filename: `${path.parse(filename).name}.${jpeg ? 'jpg' : 'png'}`, contentType: jpeg ? 'image/jpeg' : 'image/png' };
}

/** Resolve only storage keys, never fetch an event-controlled host. */
function storageKey(value: string): { key: string; manual: boolean } | null {
  // Inspect the raw path BEFORE URL normalization can erase traversal segments.
  for (const configured of [process.env.MINIO_PUBLIC_URL, process.env.MONITORING_MEDIA_BASE_URL]) {
    if (configured && value.startsWith(configured.replace(/\/+$/, '') + '/')) {
      const key = decodeURIComponent(value.slice(configured.replace(/\/+$/, '').length + 1));
      checkKey(key);
      return { key, manual: false };
    }
  }
  const raw = value.replace(/^https?:\/\/[^/]+/i, '');
  const match = raw.match(/^\/(?:api\/)?aicam-media\/(.+)$/) ?? raw.match(/^\/evidence\/(.+)$/);
  if (!match) return null;
  let key: string;
  try { key = decodeURIComponent(match[1]); } catch { throw new EvidenceError('UNSAFE_KEY', false); }
  checkKey(key);
  return { key, manual: raw.startsWith('/evidence/') };
}

function checkKey(key: string): void {
  if (!key || key.length > 1024 || key.split('/').some(s => !s || s === '.' || s === '..') || /[\\\x00-\x1f:?#%]/.test(key)) {
    throw new EvidenceError('UNSAFE_KEY', false);
  }
}

async function readLocal(root: string, key: string): Promise<Buffer | null> {
  try {
    const realRoot = await fs.realpath(root);
    const file = await fs.realpath(path.join(realRoot, key));
    const relative = path.relative(realRoot, file);
    if (relative.startsWith('..') || path.isAbsolute(relative)) throw new EvidenceError('PATH_ESCAPE', false);
    const handle = await fs.open(file, 'r');
    try {
      const stat = await handle.stat();
      if (!stat.isFile()) throw new EvidenceError('NOT_A_FILE', false);
      if (stat.size > MAX_PHOTO_BYTES) throw new EvidenceError('TOO_LARGE', false);
      // Fixed buffer also bounds reads if a writer grows the file after stat.
      const bytes = Buffer.alloc(Math.min(stat.size + 1, MAX_PHOTO_BYTES + 1));
      let size = 0;
      while (size < bytes.length) {
        const read = await handle.read(bytes, size, bytes.length - size, null);
        if (!read.bytesRead) break;
        size += read.bytesRead;
      }
      return bytes.subarray(0, size);
    } finally { await handle.close(); }
  } catch (err) {
    if (err instanceof EvidenceError) throw err;
    if (['ENOENT', 'ENOTDIR'].includes((err as NodeJS.ErrnoException).code ?? '')) return null;
    throw new EvidenceError('LOCAL_UNREADABLE', true);
  }
}

/** Existing MinIO bucket mapping; optionally sign private-bucket GETs with SigV4. */
async function readObject(key: string, fetchImpl: typeof fetch): Promise<Buffer | null> {
  if (!(process.env.MINIO_HOST || process.env.MINIO_ENDPOINT || process.env.MINIO_PUBLIC_URL)) return null;
  const base = process.env.MINIO_PUBLIC_URL ||
    `${process.env.MINIO_SECURE === 'true' ? 'https' : 'http'}://${process.env.MINIO_ENDPOINT || `${process.env.MINIO_HOST || '127.0.0.1'}:${process.env.MINIO_PORT || '9000'}`}/${process.env.MINIO_BUCKET || 'events'}`;
  const url = new URL(`${base.replace(/\/+$/, '')}/${key.split('/').map(encodeURIComponent).join('/')}`);
  const headers: Record<string, string> = {};
  const access = process.env.MINIO_ACCESS_KEY;
  const secret = process.env.MINIO_SECRET_KEY;
  if (access && secret) {
    const hash = (s: string) => createHash('sha256').update(s).digest('hex');
    const hmac = (k: string | Buffer, s: string) => createHmac('sha256', k).update(s).digest();
    const date = new Date().toISOString().replace(/[:-]|\.\d{3}/g, '');
    const day = date.slice(0, 8);
    const region = process.env.MINIO_REGION || 'us-east-1';
    const scope = `${day}/${region}/s3/aws4_request`;
    headers['x-amz-date'] = date;
    headers['x-amz-content-sha256'] = hash('');
    const names = 'host;x-amz-content-sha256;x-amz-date';
    const canonical = `GET\n${url.pathname}\n\nhost:${url.host}\nx-amz-content-sha256:${hash('')}\nx-amz-date:${date}\n\n${names}\n${hash('')}`;
    const signingKey = hmac(hmac(hmac(hmac(`AWS4${secret}`, day), region), 's3'), 'aws4_request');
    const signature = hmac(signingKey, `AWS4-HMAC-SHA256\n${date}\n${scope}\n${hash(canonical)}`).toString('hex');
    headers.Authorization = `AWS4-HMAC-SHA256 Credential=${access}/${scope}, SignedHeaders=${names}, Signature=${signature}`;
  }
  try {
    const response = await fetchImpl(url, { headers, redirect: 'error', signal: AbortSignal.timeout(5000) });
    if (!response.ok) {
      await response.body?.cancel();
      if (response.status === 404) return null;
      throw new EvidenceError('OBJECT_HTTP_ERROR', response.status >= 500 || response.status === 429);
    }
    if (Number(response.headers.get('content-length')) > MAX_PHOTO_BYTES) {
      await response.body?.cancel();
      throw new EvidenceError('TOO_LARGE', false);
    }
    const reader = response.body?.getReader();
    if (!reader) return null;
    const chunks: Uint8Array[] = [];
    let size = 0;
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        size += value.length;
        if (size > MAX_PHOTO_BYTES) throw new EvidenceError('TOO_LARGE', false);
        chunks.push(value);
      }
    } finally { await reader.cancel().catch(() => undefined); }
    return Buffer.concat(chunks);
  } catch (err) {
    if (err instanceof EvidenceError) throw err;
    throw new EvidenceError('OBJECT_UNAVAILABLE', true);
  }
}

export async function resolveTelegramEvidence(event: TelegramEventInfo, fetchImpl: typeof fetch = fetch): Promise<TelegramPhotoUpload> {
  const entries = [
    ...(event.imageUrl ? [{ url: event.imageUrl, objectKey: null }] : []),
    ...(event.evidence ?? []).filter(e => e.type === 'IMAGE'),
  ];
  let failure = new EvidenceError('NOT_READY', true);
  const seen = new Set<string>();
  for (const entry of entries.slice(0, 8)) {
    try {
      const mapping = entry.objectKey ? { key: entry.objectKey, manual: false } : storageKey(entry.url);
      if (!mapping) throw new EvidenceError('UNTRUSTED_REFERENCE', false);
      checkKey(mapping.key);
      const identity = `${mapping.manual}:${mapping.key}`;
      if (seen.has(identity)) continue;
      seen.add(identity);
      // Storage belongs to the joined camera, not to a different camera's key.
      const owners = [event.camera?.streamName, event.camera?.id].filter(Boolean);
      if (!owners.some(owner => mapping.manual
        ? mapping.key.startsWith(`snap_${owner}_`)
        : mapping.key.split('/')[0] === owner)) throw new EvidenceError('OWNER_MISMATCH', false);
      const evidenceRoot = path.resolve(__dirname, '../../../evidence');
      const configured = process.env.AICAM_EVENTS_DIR || process.env.AI_CAM_STORAGE_DIR;
      const roots = mapping.manual ? [evidenceRoot] : configured ? [path.resolve(configured)] :
        [path.resolve('../ai-cam/data/events'), '/var/lib/minio/events', evidenceRoot];
      let data: Buffer | null = null;
      for (const root of roots) {
        data = await readLocal(root, mapping.key);
        if (data) break;
      }
      data ??= mapping.manual ? null : await readObject(mapping.key, fetchImpl);
      if (!data) throw new EvidenceError('NOT_FOUND', true);
      return validatePhoto(data, path.basename(mapping.key));
    } catch (err) {
      failure = err instanceof EvidenceError ? err : new EvidenceError('UNAVAILABLE', true);
    }
  }
  throw failure;
}
