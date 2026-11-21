export interface MonitoringPause { from: string; to: string | null }

export function monitoringPauses(value: unknown): MonitoringPause[] {
  return Array.isArray(value) ? value as MonitoringPause[] : [];
}

/** Recorded time is authoritative; late pre-disable evidence remains valid. */
export function allowsDetection(camera: { isActive: boolean; deletedAt?: Date | null; monitoringPauses?: unknown }, timestamp: Date, now = new Date()): boolean {
  if (camera.deletedAt || !Number.isFinite(timestamp.getTime()) || timestamp.getTime() > now.getTime() + 30_000) return false;
  const pauses = monitoringPauses(camera.monitoringPauses);
  if (!camera.isActive && !pauses.some(p => p.to === null)) return false;
  return !pauses.some(p => timestamp >= new Date(p.from) && (p.to === null || timestamp < new Date(p.to)));
}

export function changeMonitoringPauses(value: unknown, isActive: boolean, now = new Date()): MonitoringPause[] {
  const pauses = monitoringPauses(value).map(p => ({ ...p }));
  if (isActive) {
    for (const p of pauses) if (p.to === null) p.to = now.toISOString();
  } else pauses.push({ from: now.toISOString(), to: null });
  return pauses;
}
