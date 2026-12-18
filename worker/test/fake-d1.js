// Just enough of Cloudflare's D1 interface, on Node's built-in SQLite, to run the Worker's tests without Cloudflare.
import {DatabaseSync} from 'node:sqlite';
import {readFileSync} from 'node:fs';

export function fakeD1() {
  const db = new DatabaseSync(':memory:');
  db.exec(readFileSync(new URL('../schema.sql', import.meta.url), 'utf8'));
  return {
    _db: db,
    prepare(sql) {
      const stmt = db.prepare(sql);
      let args = [];
      const q = {
        bind(...a) { args = a; return q; },
        async first() { return stmt.get(...args) ?? null; },
        async all() { return {results: stmt.all(...args)}; },
        async run() { const r = stmt.run(...args); return {success: true, meta: {changes: r.changes}}; },
      };
      return q;
    },
  };
}
