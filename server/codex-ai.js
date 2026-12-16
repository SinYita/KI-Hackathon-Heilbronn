import { execFile } from 'node:child_process';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { Codex } from '@openai/codex-sdk';

const runFile = promisify(execFile);
const cliPath = () => process.env.PLANBAR_CODEX_PATH || fileURLToPath(new URL('./node_modules/.bin/codex', import.meta.url));
const reasoningEffort = () => process.env.PLANBAR_CODEX_REASONING_EFFORT || 'low';

export async function codexStatus() {
  if (process.env.PLANBAR_AI_PROVIDER !== 'codex') return {status:'unconfigured'};
  const details = {provider:'Codex SDK', model:process.env.PLANBAR_CODEX_MODEL || null, reasoningEffort:reasoningEffort()};
  try {
    await runFile(cliPath(), ['login','status'], {timeout:4000, maxBuffer:4096});
    return {...details,status:'ready'};
  } catch (error) {
    return {...details, status:error.code === 'ENOENT' ? 'offline' : 'sign_in_required'};
  }
}

export async function askCodex(instructions, context, outputSchema, timeoutMs=75_000) {
  const directory = await mkdtemp(join(tmpdir(), 'planbar-codex-'));
  try {
    const codex = new Codex({
      codexPathOverride:cliPath(),
      config: {features:{shell_tool:false, apps:false, hooks:false, multi_agent:false}},
      configOverrides: ['mcp_servers={}', 'project_doc_max_bytes=0']
    });
    const thread = codex.startThread({
      workingDirectory:directory,
      threadSource:'planbar',
      skipGitRepoCheck:true,
      sandboxMode:'read-only',
      networkAccessEnabled:false,
      webSearchMode:'disabled',
      approvalPolicy:'never',
      modelReasoningEffort:reasoningEffort(),
      ...(process.env.PLANBAR_CODEX_MODEL ? {model:process.env.PLANBAR_CODEX_MODEL} : {})
    });
    const signal = AbortSignal.timeout(timeoutMs);
    try {
      const result = await thread.run(instructions.join('\n') + '\n\nData for this request (JSON):\n' +
        JSON.stringify(context), {signal, ...(outputSchema ? {outputSchema} : {})});
      if (!result.finalResponse?.trim()) throw new Error('Codex returned no answer.');
      return result.finalResponse.trim();
    } catch (error) {
      if (signal.aborted) throw signal.reason;
      if (/rate limit|usage limit|quota exceeded/i.test(error.message)) {
        throw Object.assign(new Error('The Codex account reached its usage limit.'), {code:'CODEX_LIMIT'});
      }
      if (/not logged in|authentication|\b401\b/i.test(error.message)) {
        throw Object.assign(new Error('Sign in to Codex on this Mac and try again.'), {code:'CODEX_AUTH'});
      }
      throw error;
    }
  } finally {
    await rm(directory, {recursive:true,force:true});
  }
}
