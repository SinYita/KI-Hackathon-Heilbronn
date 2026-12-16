// Public sample logins belong only to this loopback demo and its disposable database.
import { createHash } from 'node:crypto';
import { mkdtempSync, rmSync } from 'node:fs';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const directory = mkdtempSync(join(tmpdir(), 'planbar-demo-'));
process.once('exit', () => rmSync(directory, { recursive: true, force: true }));
const accounts = ['admin', 't1', 't2', 't3', 't4', 't5', 't6', 't7'].map(id => ({
  id,
  ...(id === 'admin' ? { role: 'admin', name: 'Psyche' } : { role: 'teacher' }),
  sha256: createHash('sha256').update('demo-' + id).digest('hex')
}));

// Set these before the server reads the local configuration.
Object.assign(process.env, {
  PLANBAR_SCHEDULE_DB: join(directory, 'demo.sqlite3'),
  PLANBAR_SCHEDULE_IDENTITIES: JSON.stringify(accounts),
  PLANBAR_AI_PROVIDER: 'disabled',
  PLANBAR_REVIEWER_NAME: '',
  PLANBAR_REVIEWER_TOKEN: ''
});
const { handleRequest } = await import('./index.mjs');
const server = createServer(handleRequest);
server.listen(Number(process.env.PLANBAR_DEMO_PORT ?? 8790), '127.0.0.1', () => {
  console.log('Planbar demo http://127.0.0.1:' + server.address().port);
  console.log('Sign in with admin / demo-admin. See docs/quick-start.md for all demo logins.');
  console.log('Demo data is temporary. Press Ctrl+C to stop.');
});
for (const signal of ['SIGINT', 'SIGTERM']) {
  process.once(signal, () => server.close(() => process.exit(0)));
}
