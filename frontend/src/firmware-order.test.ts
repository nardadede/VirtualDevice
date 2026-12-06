import { describe, expect, it } from 'vitest';
import { mergeJobs, type FirmwareJob } from './model';

const finished: FirmwareJob = { id: 'j1', device_id: 'agent:one', filename: 'app.bin', size: 32, sha256: 'a'.repeat(64), status: 'succeeded', progress: 100, message: 'Verified', created_at: '2026-10-11T00:00:00+00:00', updated_at: '2026-10-11T00:00:01.123900+00:00', simulated: true };

describe('firmware result ordering', () => {
  it('preserves a newer terminal result within the same millisecond', () => {
    const delayed = { ...finished, status: 'running' as const, progress: 90, updated_at: '2026-10-11T00:00:01.123100+00:00' };
    expect(mergeJobs([finished], [delayed])[0]).toEqual(finished);
  });
  it('accepts a newer terminal result across timestamp precision and timezone formats', () => {
    const active = { ...finished, status: 'running' as const, progress: 90, updated_at: '2026-10-11T03:00:01.123+03:00' };
    expect(mergeJobs([active], [finished])[0]).toEqual(finished);
  });
  it('does not downgrade a terminal result when timestamps are exactly tied', () => {
    expect(mergeJobs([finished], [{ ...finished, status: 'running', progress: 90 }])[0]).toEqual(finished);
  });
});
