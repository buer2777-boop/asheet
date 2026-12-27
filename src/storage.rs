use super::*;
use rusqlite::{Connection, OptionalExtension, TransactionBehavior, params};
use service::{bounded, err, invalid, limit, only, tag, text};
use std::time::Duration;

fn sql(e: rusqlite::Error) -> Value {
    json!({"code":"STORAGE_ERROR","reason":e.to_string()})
}
fn decode(s: String) -> Result<Value> {
    serde_json::from_str(&s).map_err(|_| err("CORRUPT_SNAPSHOT"))
}
fn id(v: &Value, k: &str) -> Result<String> {
    let s = text(v, k)?;
    if s.trim().is_empty() || s.len() > 256 {
        return Err(invalid());
    }
    Ok(s.to_owned())
}
fn revision(v: &Value, k: &str) -> Result<i64> {
    v[k].as_i64().filter(|n| *n > 0).ok_or_else(invalid)
}
fn head(db: &Connection, book: &str) -> Result<i64> {
    db.query_row("SELECT head FROM books WHERE book=?", [book], |r| r.get(0))
        .optional()
        .map_err(sql)?
        .ok_or_else(|| err("NOT_FOUND"))
}
fn snapshot(db: &Connection, book: &str, rev: i64) -> Result<Book> {
    let data: String = db
        .query_row(
            "SELECT snapshot FROM revisions WHERE book=? AND rev=?",
            params![book, rev],
            |r| r.get(0),
        )
        .optional()
        .map_err(sql)?
        .ok_or_else(|| err("NOT_FOUND"))?;
    parse(data.as_bytes())
}
fn access_ok(a: Access) -> bool {
    a.details && a.summaries && a.preview
}

/// One trusted host supplies the identity and permissions, never the request body.
pub struct Store {
    db: Connection,
    actor: String,
    access: Access,
    cached: Option<(String, i64, Session)>,
}
impl Store {
    pub fn open(path: &Path, actor: &str, access: Access) -> Result<Self> {
        if actor.trim().is_empty() {
            return Err(err("FORBIDDEN"));
        }
        let db = Connection::open(path).map_err(sql)?;
        db.busy_timeout(Duration::from_secs(5)).map_err(sql)?;
        db.execute_batch(
            "
 PRAGMA foreign_keys=ON;
 PRAGMA synchronous=FULL;
 BEGIN IMMEDIATE;
 CREATE TABLE IF NOT EXISTS books(book TEXT PRIMARY KEY,head INTEGER NOT NULL);
 CREATE TABLE IF NOT EXISTS revisions(
 book TEXT REFERENCES books, rev INTEGER, snapshot TEXT NOT NULL, actor TEXT NOT NULL,
 created INTEGER DEFAULT(unixepoch()), changes TEXT NOT NULL, undo_of INTEGER,
 PRIMARY KEY(book,rev));
 CREATE TABLE IF NOT EXISTS previews(
 token TEXT PRIMARY KEY DEFAULT(lower(hex(randomblob(16)))),book TEXT REFERENCES books,
 actor TEXT NOT NULL,base INTEGER NOT NULL,changes TEXT NOT NULL,undo_of INTEGER,
 expires INTEGER NOT NULL DEFAULT(unixepoch()+900));
 CREATE TABLE IF NOT EXISTS requests(
 book TEXT REFERENCES books,actor TEXT,request_id TEXT,body TEXT NOT NULL,receipt TEXT NOT NULL,
 PRIMARY KEY(book,actor,request_id));
 COMMIT;",
        )
        .map_err(sql)?;
        Ok(Self {
            db,
            actor: actor.to_owned(),
            access,
            cached: None,
        })
    }
    pub fn import(&mut self, book: &str, b: &Book) -> Result<Value> {
        if !access_ok(self.access) {
            return Err(err("FORBIDDEN"));
        }
        if book.trim().is_empty() || book.len() > 256 {
            return Err(invalid());
        }
        let data = b.encode();
        parse(data.as_bytes())?.cache()?;
        let tx = self
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)
            .map_err(sql)?;
        if tx
            .execute("INSERT OR IGNORE INTO books VALUES(?,1)", [book])
            .map_err(sql)?
            == 0
        {
            return Err(err("BOOK_EXISTS"));
        }
        tx.execute(
            "INSERT INTO revisions(book,rev,snapshot,actor,changes) VALUES(?,1,?,?,'[]')",
            params![book, data, self.actor],
        )
        .map_err(sql)?;
        tx.commit().map_err(sql)?;
        Ok(json!({"book":book,"sheet":b.name,"revision":1,"records":b.rows}))
    }
    /// Re-import is an input-only preview. Refuse structural edits or silent reordering.
    pub fn preview_import(&mut self, book: &str, base: i64, other: &Book) -> Result<Value> {
        if !access_ok(self.access) {
            return Err(err("FORBIDDEN"));
        }
        if head(&self.db, book)? != base {
            return Err(err("VERSION_CONFLICT"));
        }
        let b = snapshot(&self.db, book, base)?;
        let same_rules = |a: &[Rule], b: &[Rule]| {
            a.len() == b.len()
                && a.iter()
                    .zip(b)
                    .all(|(x, y)| x.name == y.name && x.expr == y.expr)
        };
        if b.name != other.name
            || b.key != other.key
            || b.rows != other.rows
            || b.cols.len() != other.cols.len()
            || !b
                .cols
                .iter()
                .zip(&other.cols)
                .all(|(x, y)| x.name == y.name && x.ty == y.ty)
            || !same_rules(&b.rules, &other.rules)
            || !same_rules(&b.sums, &other.sums)
        {
            return Err(err("STRUCTURE_CHANGED"));
        }
        let mut changes = vec![];
        for r in 0..b.rows {
            let key = b.cols[b.key].json(r);
            if key != other.cols[b.key].json(r) {
                return Err(err("STRUCTURE_CHANGED"));
            }
            for (x, y) in b.cols.iter().zip(&other.cols) {
                let (old, new) = (x.json(r), y.json(r));
                if old != new {
                    changes.push(json!({"key":key,"field":x.name,"expect":old,"set":new}));
                    if changes.len() > 1000 {
                        return Err(limit());
                    }
                }
            }
        }
        if changes.is_empty() {
            return Err(err("NO_CHANGES"));
        }
        self.request(&json!({"op":"preview","book":book,"baseRevision":base,"changes":changes}))
    }
    pub fn export(
        &self,
        book: &str,
        rev: Option<i64>,
        dest: &Path,
        csv: Option<(bool, bool)>,
    ) -> Result<Value> {
        if !self.access.details || !self.access.summaries {
            return Err(err("FORBIDDEN"));
        }
        if let Some(path) = self.db.path() {
            let base = Path::new(path).canonicalize().map_err(io_error)?;
            let parent = dest
                .parent()
                .filter(|p| !p.as_os_str().is_empty())
                .unwrap_or(Path::new("."));
            let abs = dest
                .canonicalize()
                .or_else(|_| {
                    parent
                        .canonicalize()
                        .map(|p| p.join(dest.file_name().unwrap_or_default()))
                })
                .map_err(io_error)?;
            let db = base.to_string_lossy().to_lowercase();
            let name = abs.to_string_lossy().to_lowercase();
            if name == db || name.starts_with(&(db + "-")) {
                return Err(err("FORBIDDEN"));
            }
        }
        let rev = rev.unwrap_or(head(&self.db, book)?);
        let b = snapshot(&self.db, book, rev)?;
        let mut out = if let Some((results, safe)) = csv {
            b.export_csv(dest, results, safe)?
        } else {
            b.save_as(dest)?;
            json!({"format":"asheet"})
        };
        out["book"] = json!(book);
        out["revision"] = json!(rev);
        Ok(out)
    }
    pub fn request(&mut self, q: &Value) -> Result<Value> {
        if q.to_string().len() > 1048576 {
            return Err(limit());
        }
        let book = id(q, "book")?;
        let op = text(q, "op")?;
        let write = matches!(op, "commit" | "revert" | "preview" | "cancel");
        if (write || matches!(op, "history" | "receipt")) && !access_ok(self.access) {
            return Err(err("FORBIDDEN"));
        }
        let tx = self
            .db
            .transaction_with_behavior(if write {
                TransactionBehavior::Immediate
            } else {
                TransactionBehavior::Deferred
            })
            .map_err(sql)?;
        let current = head(&tx, &book)?;
        let ctx = Context {
            db: &tx,
            actor: &self.actor,
            book: &book,
            current,
            access: self.access,
        };
        let mut result = match op {
            "commit" => ctx.commit(q)?,
            "receipt" => {
                only(q, &["op", "book", "requestId"])?;
                let raw = tx
                    .query_row(
                        "SELECT receipt FROM requests WHERE book=? AND actor=? AND request_id=?",
                        params![book, self.actor, id(q, "requestId")?],
                        |r| r.get::<_, String>(0),
                    )
                    .optional()
                    .map_err(sql)?
                    .ok_or_else(|| err("REQUEST_NOT_FOUND"))?;
                decode(raw)?
            }
            "head" if self.access.summaries || self.access.details => {
                only(q, &["op", "book"])?;
                json!({"revision":current})
            }
            "head" => return Err(err("FORBIDDEN")),
            "history" => ctx.history(q)?,
            "cancel" => {
                only(q, &["op", "book", "previewId"])?;
                let n = tx
                    .execute(
                        "DELETE FROM previews WHERE token=? AND book=? AND actor=?",
                        params![id(q, "previewId")?, book, self.actor],
                    )
                    .map_err(sql)?;
                if n == 0 {
                    return Err(err("PREVIEW_EXPIRED"));
                }
                json!({"cancelled":true,"revision":current})
            }
            "revert" | "preview" => ctx.preview(q, &mut self.cached)?,
            "describe" | "read" | "find" | "explain" | "distinct" | "profile" => {
                ctx.read(q, &mut self.cached)?
            }
            _ => return Err(err("UNSUPPORTED_OPERATION")),
        };
        result["book"] = json!(book);
        if result.to_string().len() > bounded(q, "maxBytes", 262144, 1048576)? {
            return Err(limit());
        }
        tx.commit().map_err(sql)?;
        Ok(result)
    }
}
struct Context<'a> {
    db: &'a Connection,
    actor: &'a str,
    book: &'a str,
    current: i64,
    access: Access,
}
impl Context<'_> {
    fn session(&self, rev: i64) -> Result<Session> {
        let mut s = Session::new(snapshot(self.db, self.book, rev)?, self.access)?;
        s.revision = format!("{}-{rev}", tag(self.book));
        Ok(s)
    }
    // Revisions are immutable. Resolve head inside each transaction before
    // reusing a snapshot. Commit still loads and validates its own baseline.
    fn cached_session<'a>(
        &self,
        rev: i64,
        cache: &'a mut Option<(String, i64, Session)>,
    ) -> Result<&'a Session> {
        if !matches!(cache, Some((book,r,_)) if book==self.book && *r==rev) {
            *cache = None;
            *cache = Some((self.book.to_owned(), rev, self.session(rev)?));
        }
        Ok(&cache.as_ref().unwrap().2)
    }
    fn read(&self, q: &Value, cache: &mut Option<(String, i64, Session)>) -> Result<Value> {
        let mut q = q.clone();
        let rev = if q.get("revision").is_some() {
            revision(&q, "revision")?
        } else {
            self.current
        };
        if rev > self.current {
            return Err(err("VERSION_CONFLICT"));
        }
        let compare = q["op"] == "explain"
            && q.get("changes").is_none()
            && q.get("baseRevision").is_none()
            && rev > 1
            && access_ok(self.access);
        let s = self.cached_session(if compare { rev - 1 } else { rev }, cache)?;
        if compare {
            let (raw, actor, created): (String, String, i64) = self
                .db
                .query_row(
                    "SELECT changes,actor,created FROM revisions WHERE book=? AND rev=?",
                    params![self.book, rev],
                    |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
                )
                .map_err(sql)?;
            let changes:Vec<_>=decode(raw)?.as_array().ok_or_else(invalid)?.iter().map(|c|json!({"key":c["key"],"field":c["field"],"expect":c["before"],"set":c["after"]})).collect();
            let mut local = q.clone();
            let obj = local.as_object_mut().unwrap();
            obj.remove("book");
            obj.remove("revision");
            local["baseRevision"] = json!(s.revision());
            local["changes"] = Value::Array(changes);
            let mut out = s.request(&local)?;
            out["revision"] = json!(rev);
            out["baseRevision"] = json!(rev - 1);
            out["actor"] = json!(actor);
            out["created"] = json!(created);
            out["auditId"] = json!(rev);
            return Ok(out);
        }

        let obj = q.as_object_mut().unwrap();
        obj.remove("book");
        obj.remove("revision");
        if q.get("changes").is_some() || q.get("baseRevision").is_some() {
            if revision(&q, "baseRevision")? != rev {
                return Err(err("VERSION_CONFLICT"));
            }
            q["baseRevision"] = json!(s.revision());
        }
        let mut out = s.request(&q)?;
        out["revision"] = json!(rev);
        if q["op"] == "describe" && access_ok(self.access) {
            out["operations"].as_array_mut().unwrap().extend(
                ["history", "commit", "cancel", "revert", "receipt", "head"].map(Value::from),
            )
        }
        Ok(out)
    }
    fn preview(&self, q: &Value, cache: &mut Option<(String, i64, Session)>) -> Result<Value> {
        let mut q = q.clone();
        if q.get("revision").is_some() {
            return Err(invalid());
        }
        if revision(&q, "baseRevision")? != self.current {
            return Err(err("VERSION_CONFLICT"));
        }
        let mut undo = None;
        if q["op"] == "revert" {
            only(
                &q,
                &[
                    "op",
                    "book",
                    "baseRevision",
                    "targetRevision",
                    "maxBytes",
                    "cursor",
                    "limit",
                ],
            )?;
            let target = revision(&q, "targetRevision")?;
            q["changes"] = self.reverse(target)?;
            undo = Some(target);
            q.as_object_mut().unwrap().remove("targetRevision");
            q["op"] = json!("preview");
        }
        let s = self.cached_session(self.current, cache)?;
        q.as_object_mut().unwrap().remove("book");
        q["baseRevision"] = json!(s.revision());
        let cap = bounded(&q, "maxBytes", 262144, 1048576)?;
        let reserve = 64 + self.book.len();
        if cap <= reserve {
            return Err(limit());
        }
        q["maxBytes"] = json!(cap - reserve);
        let mut out = s.request(&q)?;
        if out["counts"]["direct"] == 0 {
            return Err(err("NO_CHANGES"));
        }
        self.db
            .execute("DELETE FROM previews WHERE expires<=unixepoch()", [])
            .map_err(sql)?;
        let existing=self.db.query_row(
        "SELECT token,expires FROM previews WHERE book=? AND actor=? AND base=? AND changes=? AND undo_of IS ?",
        params![self.book,self.actor,self.current,q["changes"].to_string(),undo],|r|Ok((r.get::<_,String>(0)?,r.get::<_,i64>(1)?))).optional().map_err(sql)?;
        let (token, expires) = if let Some(pair) = existing {
            pair
        } else {
            self.db.query_row("INSERT INTO previews(book,actor,base,changes,undo_of) VALUES(?,?,?,?,?) RETURNING token,expires",params![self.book,self.actor,self.current,q["changes"].to_string(),undo],|r|Ok((r.get(0)?,r.get(1)?))).map_err(sql)?
        };
        out["previewId"] = json!(token);
        out["expiresAt"] = json!(expires);
        out["revision"] = json!(self.current);
        out["baseRevision"] = json!(self.current);
        if let Some(target) = undo {
            out["undoOf"] = json!(target)
        }
        Ok(out)
    }
    fn commit(&self, q: &Value) -> Result<Value> {
        only(q, &["op", "book", "baseRevision", "previewId", "requestId"])?;
        let request = id(q, "requestId")?;
        let body = q.to_string();
        if let Some((prev, receipt)) = self
            .db
            .query_row(
                "SELECT body,receipt FROM requests WHERE book=? AND actor=? AND request_id=?",
                params![self.book, self.actor, request],
                |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
            )
            .optional()
            .map_err(sql)?
        {
            if prev != body {
                return Err(err("REQUEST_ID_REUSED"));
            }
            return decode(receipt);
        }
        let token = id(q, "previewId")?;
        let (base,changes,undo):(i64,String,Option<i64>)=self.db.query_row("SELECT base,changes,undo_of FROM previews WHERE token=? AND book=? AND actor=? AND expires>unixepoch()",params![token,self.book,self.actor],|r|Ok((r.get(0)?,r.get(1)?,r.get(2)?))).optional().map_err(sql)?.ok_or_else(||err("PREVIEW_EXPIRED"))?;
        if revision(q, "baseRevision")? != base || base != self.current {
            return Err(err("VERSION_CONFLICT"));
        }
        let s = self.session(base)?;
        let trial_q =
            json!({"op":"preview","baseRevision":s.revision(),"changes":decode(changes)?});
        let t = s.trial(&trial_q)?;
        let data = s.book.encode_trial(&t);
        parse(data.as_bytes())?.cache()?;
        let mut audit = vec![];
        for (&row, inputs) in &t.inputs {
            for (&f, (value, _)) in inputs {
                audit.push(json!({"key":s.book.cols[s.book.key].json(row),"field":s.book.field(f),"before":s.book.cols[f].json(row),"after":value}));
            }
        }
        let next = base + 1;
        let mut receipt = json!({"book":self.book,"revision":next,"baseRevision":base,"auditId":next,"requestId":request,"committed":true});
        s.preview(&trial_q, &mut receipt, 261632, &t)?;
        receipt["baseRevision"] = json!(base);
        receipt["previewId"] = json!(token);
        receipt.as_object_mut().unwrap().remove("nextCursor");
        if receipt["truncated"] == true {
            receipt["historyRevision"] = json!(next)
        }
        if self
            .db
            .execute(
                "UPDATE books SET head=? WHERE book=? AND head=?",
                params![next, self.book, base],
            )
            .map_err(sql)?
            != 1
        {
            return Err(err("VERSION_CONFLICT"));
        }
        self.db.execute("INSERT INTO revisions(book,rev,snapshot,actor,changes,undo_of) VALUES(?,?,?,?,?,?)",params![self.book,next,data,self.actor,json!(audit).to_string(),undo]).map_err(sql)?;
        self.db
            .execute(
                "INSERT INTO requests VALUES(?,?,?,?,?)",
                params![self.book, self.actor, request, body, receipt.to_string()],
            )
            .map_err(sql)?;
        self.db
            .execute("DELETE FROM previews WHERE token=?", [token])
            .map_err(sql)?;
        Ok(receipt)
    }
    fn reverse(&self, target: i64) -> Result<Value> {
        if target <= 1 || target > self.current {
            return Err(err("INVALID_REVISION"));
        }
        let mut query = self
            .db
            .prepare("SELECT changes FROM revisions WHERE book=? AND rev>=? ORDER BY rev")
            .map_err(sql)?;
        let mut rows = query.query(params![self.book, target]).map_err(sql)?;
        let mut touched = std::collections::HashSet::new();
        let mut reverse = vec![];
        let mut first = true;
        while let Some(r) = rows.next().map_err(sql)? {
            let changes = decode(r.get(0).map_err(sql)?)?;
            for c in changes.as_array().ok_or_else(invalid)? {
                let key = (&c["key"], &c["field"]);
                if first {
                    touched.insert((key.0.clone(), key.1.clone()));
                    reverse.push(
                        json!({"key":key.0,"field":key.1,"expect":c["after"],"set":c["before"]}),
                    )
                } else if touched.contains(&(key.0.clone(), key.1.clone())) {
                    return Err(err("REVERT_CONFLICT"));
                }
            }
            first = false;
        }
        Ok(Value::Array(reverse))
    }
    fn history(&self, q: &Value) -> Result<Value> {
        only(
            q,
            &["op", "book", "revision", "cursor", "limit", "maxBytes"],
        )?;
        let top = if q.get("revision").is_some() {
            revision(q, "revision")?
        } else {
            self.current
        };
        if top > self.current {
            return Err(err("VERSION_CONFLICT"));
        }
        let max = bounded(q, "limit", 50, 1000)?;
        let cap = bounded(q, "maxBytes", 262144, 1048576)?;
        let mut query=self.db.prepare("SELECT rev,actor,created,changes,undo_of FROM revisions WHERE book=? AND rev<=? ORDER BY rev DESC LIMIT ?").map_err(sql)?;
        let start = if q.get("cursor").is_some() {
            let cursor = text(q, "cursor")?;
            let (prefix, n) = cursor.split_once(':').ok_or_else(invalid)?;
            if prefix != tag(&format!("{}:{top}", self.book)) {
                return Err(err("INVALID_CURSOR"));
            }
            n.parse::<i64>()
                .ok()
                .filter(|n| *n >= 1 && *n <= top)
                .ok_or_else(invalid)?
        } else {
            top
        };
        let mut rows = query
            .query(params![self.book, start, max as i64])
            .map_err(sql)?;
        let mut entries = vec![];
        let mut next = start;
        let mut remaining = cap.saturating_sub(160 + self.book.len());
        while let Some(r) = rows.next().map_err(sql)? {
            let rev: i64 = r.get(0).map_err(sql)?;
            let entry = json!({"revision":rev,"parent":rev-1,"actor":r.get::<_,String>(1).map_err(sql)?,"created":r.get::<_,i64>(2).map_err(sql)?,"direct":decode(r.get(3).map_err(sql)?)?,"undoOf":r.get::<_,Option<i64>>(4).map_err(sql)?});
            let len = entry.to_string().len() + 1;
            if len > remaining {
                if entries.is_empty() {
                    return Err(limit());
                }
                break;
            }
            remaining -= len;
            entries.push(entry);
            next = rev - 1;
        }
        let cursor = (next > 0).then(|| format!("{}:{next}", tag(&format!("{}:{top}", self.book))));
        Ok(json!({"revision":top,"entries":entries,"truncated":next>0,"nextCursor":cursor}))
    }
}
