import { describe, expect, it } from 'vitest';
import { mergeJobs, type FirmwareJob } from './model';

const job: FirmwareJob = { id: 'flash-1', device_id: 'agent:board', filename: 'demo.bin', size: 20, sha256: 'a'.repeat(64), status: 'unknown', progress: 20, message: 'Unknown outcome', created_at: '2026-10-11T00:00:00Z', updated_at: '2026-10-11T00:00:01.000001Z', simulated: true };
describe('firmware recovery response ordering', () => {
  it('retains backup and integrity metadata when a newer legacy report contains no optional fields', () => {
    const known = { ...job, phase: 'recovery_required' as const, integrity: 'failed' as const, rollback_status: 'ready' as const, backup_sha256: 'b'.repeat(64) };
    const [merged] = mergeJobs([known], [{ ...job, updated_at: '2026-10-11T00:00:01.000002Z' }]);
    expect(merged).toMatchObject({ phase: 'recovery_required', integrity: 'failed', rollback_status: 'ready', backup_sha256: 'b'.repeat(64) });
  });
  it('does not erase a known backup digest with partial null metadata', () => {
    const known = { ...job, rollback_status: 'ready' as const, backup_sha256: 'b'.repeat(64) };
    const [merged] = mergeJobs([known], [{ ...job, backup_sha256: null, updated_at: '2026-10-11T00:00:02Z' }]);
    expect(merged).toMatchObject({ rollback_status: 'ready', backup_sha256: 'b'.repeat(64) });
  });
  it('does not overwrite authoritative restore completion with a delayed accepted receipt', () => {
    const finished = { ...job, status: 'failed' as const, phase: 'completed' as const, rollback_status: 'succeeded' as const, backup_sha256: 'b'.repeat(64), updated_at: '2026-10-11T00:00:01.000003Z' };
    const receipt = { ...job, status: 'running' as const, phase: 'rolling_back' as const, rollback_status: 'running' as const, updated_at: '2026-10-11T00:00:01.000002Z' };
    expect(mergeJobs([finished], [receipt])).toEqual([finished]);
  });
});
