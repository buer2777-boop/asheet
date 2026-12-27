import { expect, test, vi, beforeEach, afterEach } from 'vitest';
import { spawnSync } from 'node:child_process';
import { resolve, join } from 'node:path';
import { tmpdir } from 'node:os';
import { mkdtempSync, rmSync, readFileSync, writeFileSync } from 'node:fs';
import { ASheet, EngineError } from '../src/index';

const executable = resolve(process.env.CARGO_TARGET_DIR || '../../target', 'release/asheet.exe');
const sales = resolve('../../examples/sales.asheet');
const book = '销售';
let home: string, sdk: ASheet;
beforeEach(() => {
  home = mkdtempSync(join(tmpdir(), '销售 & '));
  sdk = new ASheet({ executable, home });
});
afterEach(() => {
  vi.restoreAllMocks();
  rmSync(home, { recursive: true, force: true, maxRetries: 5 });
});
function cli(args: string[], input?: unknown) {
  const r = spawnSync(executable, args, {
    input: JSON.stringify(input),
    encoding: 'utf8',
    env: { ...process.env, ASHEET_HOME: home },
  });
  return JSON.parse(r.status === 0 ? r.stdout : r.stderr);
}
const raw = (q: unknown) => cli(['request'], q);
const preview = (baseRevision = 1, from = '200', to = '180') => ({
  book,
  op: 'preview' as const,
  baseRevision,
  changes: [{ key: '002', field: 'quantity', expect: { number: from }, set: { number: to } }],
});
async function prepare() {
  await sdk.importFile(sales, book);
  const p = await sdk.request(preview());
  return { book, op: 'commit' as const, baseRevision: 1, previewId: p.previewId!, requestId: 'once' };
}
test('cross-entry decimal, string key and diagnostics', async () => {
  const src = readFileSync(sales, 'utf8');
  const file = join(home, '数据 & 1.asheet');
  writeFileSync(
    file,
    src
      .replace('200,30.00', '9007199254740993,30.00')
      .replace('quantity * price', 'ROUND(quantity * price, 2)'),
  );
  const out = await sdk.calculate(file);
  expect(out).toEqual(cli(['calculate', file]));
  expect(out.rows[1]).toMatchObject({
    id: '002',
    quantity: '9007199254740993',
    revenue: '270215977642229790.00',
  });
  for (const bad of [
    src.replace('002', '001'),
    src.replace('* price', '* missing'),
    src.replace('30.00', '30.001'),
  ]) {
    writeFileSync(file, bad);
    const err = cli(['calculate', file]);
    expect(err.code).toBeTruthy();
    await expect(sdk.calculate(file)).rejects.toMatchObject({ code: err.code, detail: err });
  }
});
test('same diffs and pinned explanation across preview, commit and retry', async () => {
  await sdk.importFile(sales, book);
  const q = preview(),
    p = await sdk.request(q),
    other = raw(q);
  expect(p.direct).toEqual(other.direct);
  expect(p.derived).toEqual(other.derived);
  expect((await sdk.income(book)).total).toBe('20000.00');
  const c = { op: 'commit' as const, book, baseRevision: 1, previewId: p.previewId!, requestId: 'r1' };
  expect(await sdk.request(c)).toEqual(raw(c));
  for (const query of [
    { book, op: 'read', key: '002' },
    { book, op: 'explain', key: '002', summary: 'total_revenue', depth: 2 },
  ] as const)
    expect(await sdk.request(query)).toEqual(raw(query));
  expect(await sdk.income(book)).toMatchObject({
    key: '002',
    total: '19400.00',
    delta: '-600.00',
    revision: 2,
  });
  expect((await sdk.income(book, 1)).total).toBe('20000.00');
  await expect(sdk.request(q)).rejects.toMatchObject({ code: raw(q).code });
});
test.each([
  { version: '0.3.0' },
  { protocol: 'm5' },
  { fileProtocol: null },
  { formats: [] },
  { calculations: [] },
  { capabilities: ['head'] },
])('rejects before writing %o', async (mismatch) => {
  const c = await prepare();
  const version = await sdk.version();
  const run = vi.spyOn(sdk as any, 'run').mockResolvedValue({ ...version, ...mismatch });
  await expect(sdk.request(c)).rejects.toThrow(/升级/);
  expect(run.mock.calls).toEqual([[['version', '--json']]]);
  expect(raw({ op: 'head', book }).revision).toBe(1);
});
test.each(['stored', 'missing', 'different'])('timeout reconciliation %s', async (mode) => {
  const c = await prepare();
  const orig = (sdk as any).run.bind(sdk);
  let writes = 0;
  vi.spyOn(sdk as any, 'run').mockImplementation(async (args: any, input: any) => {
    if (input?.op !== 'commit') return orig(args, input);
    writes++;
    if (mode !== 'missing') await orig(args, c);
    throw new EngineError('TIMEOUT');
  });
  if (mode === 'stored') expect((await sdk.request(c)).revision).toBe(2);
  else
    await expect(sdk.request({ ...c, previewId: 'another' })).rejects.toMatchObject({
      code: 'COMMIT_UNCERTAIN',
    });
  expect(writes).toBe(1);
});
test('subscription observes committed heads, ignores replay and stops', async () => {
  const c = await prepare(),
    seen: number[] = [],
    errors: unknown[] = [];
  const stop = sdk.subscribe(
    book,
    (v) => seen.push(v.revision),
    (e) => errors.push(e),
  );
  try {
    await vi.waitFor(() => expect(seen).toEqual([1]), { timeout: 5000 });
    raw(c);
    raw(c);
    await vi.waitFor(() => expect(seen).toEqual([1, 2]), { timeout: 5000 });
  } finally {
    stop();
  }
  raw({ ...c, previewId: raw(preview(2, '180', '160')).previewId, baseRevision: 2, requestId: 'next' });
  await new Promise((done) => setTimeout(done, 250));
  expect(errors).toEqual([]);
  expect(seen).toEqual([1, 2]);
}, 15000);

test('cancel discards preview and denies stale commit', async () => {
  const c = await prepare();
  expect((await sdk.request({ op: 'cancel', book, previewId: c.previewId })).cancelled).toBe(true);
  await expect(sdk.request(c)).rejects.toMatchObject({ code: 'PREVIEW_EXPIRED' });
  expect((await sdk.request({ op: 'head', book })).revision).toBe(1);
});
test('relative paths, absent engine and oversized output fail closed', async () => {
  expect(() => new ASheet({ home, executable: 'asheet.exe' })).toThrow('ABSOLUTE_PATH_REQUIRED');
  await expect(ASheet.bundled(home, home).version()).rejects.toMatchObject({
    code: 'ENGINE_UNAVAILABLE',
  });
  await expect(new ASheet({ home, executable, maxOutput: 10 }).version()).rejects.toMatchObject({
    code: 'OUTPUT_TOO_LARGE',
  });
});
