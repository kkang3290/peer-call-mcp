#!/usr/bin/env node
/** Optional interoperability check, using the official TypeScript MCP SDK.
 * node scripts/verify-sdk.mjs /path/to/node_modules/@modelcontextprotocol/sdk /absolute/python3
 * Does not invoke a model or touch existing client configuration.
 */
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, writeFile, readFile, realpath, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { randomUUID } from 'node:crypto';

const sdk = process.argv[2];
const python = process.argv[3];
if (!sdk || !python || !path.isAbsolute(sdk) || !path.isAbsolute(python)) {
  throw new Error('Usage: node scripts/verify-sdk.mjs /absolute/sdk-package-directory /absolute/python3');
}
const { Client } = await import(pathToFileURL(path.join(sdk, 'dist/esm/client/index.js')).href);
const { StdioClientTransport } = await import(pathToFileURL(path.join(sdk, 'dist/esm/client/stdio.js')).href);
const root = await realpath(await mkdtemp(path.join(tmpdir(), 'peercall-sdk-contract-')));
const owner = randomUUID();
await writeFile(path.join(root, '.test-owner'), owner);
const project = path.join(root, 'project');
await mkdir(project);
const server = fileURLToPath(new URL('../peer_call_mcp.py', import.meta.url));
const clients = new Map();
try {
  for (const name of ['claude', 'codex', 'antigravity']) {
    const client = new Client({ name: `interop-${name}`, version: '1.0.0' });
    await client.connect(new StdioClientTransport({ command: python, args: [
      '-I', server, '--project', project, '--state', path.join(root, 'state'), '--client', name, 'serve',
    ] }));
    clients.set(name, client);
  }
  const call = async (name, tool, args = {}) => {
    const result = await clients.get(name).callTool({ name: tool, arguments: args });
    assert.notEqual(result.isError, true, JSON.stringify(result));
    return result.structuredContent;
  };
  const tools = await clients.get('claude').listTools();
  assert.ok(tools.tools.some(t => t.name === 'task_result'));
  assert.deepEqual(tools.tools.find(t => t.name === 'task_create').inputSchema.properties.target.enum, ['codex', 'antigravity']);
  const task = await call('claude', 'task_create', {
    target: 'codex', title: 'Independent review', instruction: 'Check API boundaries; return actual evidence.',
    mode: 'review', acceptance: ['Document findings'], idempotency_key: 'sdk-contract',
  });
  assert.equal((await call('codex', 'task_inbox')).items[0].id, task.id);
  const claim = await call('codex', 'task_claim', { task_id: task.id });
  assert.ok(claim.lease_token);
  assert.equal((await call('antigravity', 'task_get', { task_id: task.id })).lease_token, undefined);
  await call('codex', 'task_submit', {
    task_id: task.id, lease_token: claim.lease_token, summary: 'SDK transport contract verified',
    changed_paths: [], checks: [{ command: 'SDK roundtrip', outcome: 'passed' }], risks: [],
  });
  const reviewed = await call('claude', 'task_get', { task_id: task.id });
  assert.equal(reviewed.status, 'submitted');
  assert.equal(reviewed.receipt.summary, 'SDK transport contract verified');
  const decision = { task_id: task.id, decision: 'accept', reason: 'Verified via official SDK' };
  const stale = await clients.get('claude').callTool({
    name: 'task_decide', arguments: { ...decision, expected_attempt: reviewed.attempt + 1 },
  });
  assert.equal(stale.isError, true);
  assert.match(stale.structuredContent.error, /STALE_ATTEMPT/);
  const accepted = await call('claude', 'task_decide', { ...decision, expected_attempt: reviewed.attempt });
  assert.equal(accepted.status, 'accepted');
  const ui = await call('codex', 'task_create', { target: 'antigravity', title: 'UI review', instruction: 'Review empty states' });
  const uiClaim = await call('antigravity', 'task_claim', { task_id: ui.id });
  await call('antigravity', 'task_submit', {
    task_id: ui.id, lease_token: uiClaim.lease_token, summary: 'No UI available in this transport fixture',
    changed_paths: [], checks: [{ command: 'UI inspection', outcome: 'skipped' }], risks: ['Fixture only'],
  });
  assert.equal((await clients.get('antigravity').getPrompt({ name: 'collaborate' })).messages.length, 1);
  const resource = await clients.get('antigravity').readResource({ uri: 'peercall://project' });
  assert.equal(JSON.parse(resource.contents[0].text).client, 'antigravity');
  const bad = await clients.get('codex').callTool({ name: 'task_claim', arguments: { task_id: task.id } });
  assert.equal(bad.isError, true);
  console.log('PASS: official MCP SDK → 3 stdio clients → shared SQLite → claim/receipt/accept, prompts/resources, errors');
} finally {
  await Promise.allSettled([...clients.values()].map(c => c.close()));
  // Only delete the fresh test directory after reading our own ownership evidence.
  const base = await realpath(tmpdir());
  const actual = await realpath(root);
  if (path.dirname(actual) === base && path.basename(actual).startsWith('peercall-sdk-contract-') &&
      await readFile(path.join(actual, '.test-owner'), 'utf8') === owner) {
    await rm(actual, { recursive: true });
  }
}
