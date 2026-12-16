import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

test('Demo uses the documented roles and leaves the configured database alone', { timeout: 45000 }, async t => {
  const dir = mkdtempSync(join(tmpdir(), 'planbar-check-'));
  const original = join(dir, 'existing.sqlite3');
  writeFileSync(original, 'untouched');
  const child = spawn(process.execPath, [fileURLToPath(new URL('./demo.mjs', import.meta.url))], {
    env: { ...process.env, PLANBAR_SCHEDULE_DB: original, PLANBAR_SCHEDULE_IDENTITIES: '[]', PLANBAR_DEMO_PORT: '0' },
    stdio: ['ignore', 'pipe', 'inherit']
  });
  const finished = once(child, 'exit');
  t.after(async () => {
    if (child.exitCode === null) child.kill();
    await finished;
    rmSync(dir, { recursive: true, force: true });
  });
  const [chunk] = await Promise.race([once(child.stdout, 'data'), finished]);
  const base = String(chunk).match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
  assert.ok(base, 'Demo did not start');
  const names = ['Psyche', 'Lena Hoffmann', 'Markus Weber', 'Anna Schneider', 'Jonas Becker', 'Sofia Wagner', 'Tim Fischer', 'Clara Meyer'];
  for (const [i, name] of names.entries()) {
    const username = i ? 't' + i : 'admin';
    const response = await fetch(base + '/api/schedule/login', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password: 'demo-' + username })
    });
    assert.equal(response.status, 200);
    assert.deepEqual((await response.json()).user, { id: username, role: i ? 'teacher' : 'admin', name });
    if (!i) {
      const calendar = await fetch(base + '/api/schedule', {
        method: 'POST', headers: { 'Content-Type': 'application/json', cookie: response.headers.get('set-cookie').split(';')[0] },
        body: JSON.stringify({ action: 'published_calendar' })
      });
      assert.equal(calendar.status, 200);
      assert.deepEqual((await calendar.json()).plans, []);
    }
  }
  assert.equal(readFileSync(original, 'utf8'), 'untouched');
});
