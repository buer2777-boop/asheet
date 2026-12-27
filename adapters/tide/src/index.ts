import { spawn } from 'node:child_process';
import { isAbsolute, join } from 'node:path';
import { watch } from 'node:fs';

export type Cell = string | boolean | null;
export type Change = {
  key: Cell;
  field: string;
  expect: Cell | { number: string };
  set: Cell | { number: string };
  sheet?: string;
};
type Page = { cursor?: string; limit?: number; maxBytes?: number };
export type Request = { book: string } & (
  | { op: 'head' }
  | { op: 'describe'; revision?: number }
  | ({
      op: 'find' | 'read';
      key?: Cell;
      fields?: string[];
      filter?: Record<string, Cell>;
      unique?: boolean;
      revision?: number;
    } & Page)
  | ({ op: 'preview'; baseRevision: number; changes: Change[] } & Page)
  | { op: 'commit'; previewId: string; requestId: string; baseRevision: number }
  | { op: 'receipt'; requestId: string }
  | { op: 'cancel'; previewId: string }
  | ({ op: 'history'; revision?: number } & Page)
  | ({ op: 'revert'; baseRevision: number; targetRevision: number } & Page)
  | {
      op: 'explain';
      field?: string;
      summary?: string;
      key?: Cell;
      depth?: number;
      revision?: number;
      baseRevision?: number;
      changes?: Change[];
    }
);
export interface Difference {
  key?: Cell;
  field?: string;
  summary?: string;
  before: Cell;
  after: Cell;
  delta?: string;
}
export interface Explanation extends Difference {
  value: Cell;
  formula?: string;
  inputs?: Explanation[];
}
export interface Reply {
  book: string;
  revision: number;
  sheet?: string;
  baseRevision?: number;
  cancelled?: boolean;
  previewId?: string;
  requestId?: string;
  committed?: boolean;
  summaries?: Record<string, string>;
  direct?: Difference[];
  derived?: Difference[];
  rows?: Record<string, Cell>[];
  entries?: { revision: number; direct: Difference[] }[];
  explanation?: Explanation;
  truncated?: boolean;
  nextCursor?: string | null;
  total?: number;
}
export type Options = { executable: string; home: string; timeoutMs?: number; maxOutput?: number };
export class EngineError extends Error {
  constructor(
    readonly code: string,
    readonly detail: Record<string, unknown> = {},
  ) {
    super(code === 'INCOMPATIBLE' ? 'ASheet 协议不兼容，请升级引擎和适配器。' : code);
  }
}
export type Income = {
  book: string;
  revision: number;
  total: string;
  delta?: string;
  changes: Difference[];
  explanation: Explanation;
  key?: Cell;
  count: number;
};
const numeric = (v: unknown): v is string => typeof v === 'string' && /^-?\d+(\.\d+)?$/.test(v);
export class ASheet {
  private readonly options: Options;
  constructor(options: Options) {
    if (!isAbsolute(options.executable) || !isAbsolute(options.home))
      throw new EngineError('ABSOLUTE_PATH_REQUIRED');
    this.options = { ...options };
  }
  static bundled(resources: string, home: string) {
    return new ASheet({ executable: join(resources, 'asheet.exe'), home });
  }
  private run(args: string[], input?: unknown): Promise<any> {
    const { executable, home, timeoutMs = 30000, maxOutput = 2 * 1024 * 1024 } = this.options;
    const data = input === undefined ? '' : JSON.stringify(input);
    if (Buffer.byteLength(data) > 1048576) throw new EngineError('LIMIT_EXCEEDED');
    return new Promise((resolve, reject) => {
      const child = spawn(executable, args, {
        shell: false,
        windowsHide: true,
        env: { ...process.env, ASHEET_HOME: home },
        stdio: 'pipe',
      });
      let size = 0,
        failed = '',
        stdout = Buffer.alloc(0),
        stderr = Buffer.alloc(0);
      const timer = setTimeout(() => {
        failed = 'TIMEOUT';
        child.kill();
      }, timeoutMs);
      const accept = (chunk: Buffer) => {
        size += chunk.length;
        if (size > maxOutput) {
          failed = 'OUTPUT_TOO_LARGE';
          child.kill();
          return false;
        }
        return true;
      };
      child.stdout.on('data', (chunk: Buffer) => {
        if (accept(chunk)) stdout = Buffer.concat([stdout, chunk]);
      });
      child.stderr.on('data', (chunk: Buffer) => {
        if (accept(chunk)) stderr = Buffer.concat([stderr, chunk]);
      });
      child.stdin.on('error', () => {}); // exit status and the structured diagnostic are authoritative
      child.on('error', () => {
        clearTimeout(timer);
        reject(new EngineError('ENGINE_UNAVAILABLE'));
      });
      child.on('close', (status, signal) => {
        clearTimeout(timer);
        if (failed || signal) return reject(new EngineError(failed || 'INTERRUPTED'));
        try {
          const v = JSON.parse((status === 0 ? stdout : stderr).toString('utf8'));
          if (!v || typeof v !== 'object' || Array.isArray(v)) throw Error();
          if (status !== 0)
            return reject(new EngineError(typeof v.code === 'string' ? v.code : 'ENGINE_ERROR', v));
          resolve(v);
        } catch {
          reject(new EngineError('BAD_RESPONSE'));
        }
      });
      child.stdin.end(data, 'utf8');
    });
  }
  async version() {
    const v = await this.run(['version', '--json']);
    if (
      !/^0\.[456]\.\d+$/.test(v.version) ||
      v.protocol !== 'm3-v1' ||
      v.fileProtocol !== 'm2-v1' ||
      !Array.isArray(v.formats) ||
      !v.formats.includes('0.2') ||
      !Array.isArray(v.calculations) ||
      !v.calculations.includes('decimal-v1') ||
      !Array.isArray(v.capabilities) ||
      !['receipt', 'head'].every((x) => v.capabilities.includes(x))
    )
      throw new EngineError('INCOMPATIBLE');
    return v;
  }
  async importFile(file: string, book: string): Promise<Reply> {
    if (!isAbsolute(file)) throw new EngineError('ABSOLUTE_PATH_REQUIRED');
    await this.version();
    const result = await this.run(['import', file, '--book', book]);
    if (result.book !== book || result.revision !== 1) throw new EngineError('BAD_RESPONSE');
    return result;
  }
  async calculate(file: string) {
    if (!isAbsolute(file)) throw new EngineError('ABSOLUTE_PATH_REQUIRED');
    await this.version();
    return this.run(['calculate', file]);
  }
  async request(input: Request): Promise<Reply> {
    const q = structuredClone(input);
    await this.version();
    const call = async (query: Request): Promise<Reply> => {
      const out = await this.run(['request'], query);
      if (
        out.book !== query.book ||
        !Number.isSafeInteger(out.revision) ||
        out.revision < 1 ||
        ('revision' in query && query.revision !== undefined && out.revision !== query.revision) ||
        ('requestId' in query &&
          (out.requestId !== query.requestId ||
            out.committed !== true ||
            (q.op === 'commit' &&
              (out.baseRevision !== q.baseRevision || out.previewId !== q.previewId))))
      )
        throw new EngineError('BAD_RESPONSE');
      return out;
    };
    try {
      return await call(q);
    } catch (e) {
      if (
        q.op !== 'commit' ||
        !(e instanceof EngineError) ||
        !['TIMEOUT', 'INTERRUPTED', 'BAD_RESPONSE', 'OUTPUT_TOO_LARGE'].includes(e.code)
      )
        throw e;
      // No second write on an ambiguous exit.
      try {
        return await call({ op: 'receipt', book: q.book, requestId: q.requestId });
      } catch {
        throw new EngineError('COMMIT_UNCERTAIN', { book: q.book, requestId: q.requestId });
      }
    }
  }
  async income(book: string, revision?: number): Promise<Income> {
    const info = await this.request({ op: 'describe', book, revision });
    const rev = info.revision,
      total = info.summaries?.total_revenue;
    if (info.sheet !== 'sales' || !numeric(total)) throw new EngineError('INVALID_BINDING');
    const history = await this.request({
      op: 'history',
      book,
      revision: rev,
      limit: 1,
      maxBytes: 1048576,
    });
    const entry = history.entries?.[0];
    if (!entry || entry.revision !== rev || !Array.isArray(entry.direct))
      throw new EngineError('BAD_RESPONSE');
    const changes = entry.direct;
    const keys = new Set(changes.map((x) => x.key));
    const key = keys.size === 1 ? changes[0].key : undefined;
    const { explanation } = await this.request({
      op: 'explain',
      book,
      revision: rev,
      summary: 'total_revenue',
      key,
      depth: 2,
    });
    if (!explanation || explanation.value !== total) throw new EngineError('BAD_RESPONSE');
    return {
      book,
      revision: rev,
      total,
      delta: explanation.delta,
      key,
      changes: changes.slice(0, 20),
      count: changes.length,
      explanation,
    };
  }
  subscribe(book: string, update: (v: Income) => void, error: (e: unknown) => void) {
    let stopped = false,
      busy = false,
      pending = false,
      seen = 0,
      timer: NodeJS.Timeout | undefined;
    const refresh = async () => {
      if (stopped) return;
      if (busy) {
        pending = true;
        return;
      }
      busy = true;
      try {
        const { revision } = await this.request({ op: 'head', book });
        if (revision > seen && !stopped) {
          const v = await this.income(book, revision);
          if (!stopped) {
            seen = revision;
            update(v);
          }
        }
      } catch (e) {
        if (!stopped) error(e);
      } finally {
        busy = false;
        if (pending) {
          pending = false;
          void refresh();
        }
      }
    };
    const watcher = watch(this.options.home, { persistent: false }, (_, file) => {
      if (file && !file.startsWith('books.sqlite3')) return;
      clearTimeout(timer);
      timer = setTimeout(refresh, 100);
    });
    watcher.on('error', (e) => {
      if (!stopped) error(e);
    });
    void refresh();
    return () => {
      stopped = true;
      clearTimeout(timer);
      watcher.close();
    };
  }
}
