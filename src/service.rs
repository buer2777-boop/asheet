use super::*;
use dependency::{Cache, Graph, Trial};
use std::collections::{HashMap, hash_map::DefaultHasher};
use std::hash::{Hash, Hasher};

#[derive(Clone, Copy)]
pub struct Access {
    pub details: bool,
    pub summaries: bool,
    pub preview: bool,
}
impl Access {
    pub const FULL: Self = Self {
        details: true,
        summaries: true,
        preview: true,
    };
}
pub struct Session {
    pub(crate) book: Book,
    pub(crate) graph: Graph,
    pub(crate) cache: Cache,
    pub(crate) keys: HashMap<Value, usize>,
    pub(crate) access: Access,
    pub(crate) revision: String,
}
pub(crate) fn tag(s: &str) -> String {
    let mut h = DefaultHasher::new();
    s.hash(&mut h);
    format!("{:016x}", h.finish())
}
pub(crate) fn err(code: &str) -> Value {
    json!({"code":code})
}
pub(crate) fn invalid() -> Value {
    err("INVALID_REQUEST")
}
pub(crate) fn limit() -> Value {
    err("LIMIT_EXCEEDED")
}
pub(crate) fn text<'a>(v: &'a Value, k: &str) -> Result<&'a str> {
    v[k].as_str().ok_or_else(invalid)
}
pub(crate) fn bounded(v: &Value, k: &str, default: usize, max: usize) -> Result<usize> {
    let n = match v.get(k) {
        None => default,
        Some(n) => n.as_u64().ok_or_else(invalid)? as usize,
    };
    if n > max || n == 0 {
        return Err(limit());
    }
    Ok(n)
}
pub(crate) fn only(v: &Value, allowed: &[&str]) -> Result<()> {
    if v.as_object()
        .ok_or_else(invalid)?
        .keys()
        .any(|k| !allowed.contains(&k.as_str()))
    {
        return Err(invalid());
    }
    Ok(())
}
fn unwrap_value(v: &Value) -> Result<&Value> {
    if let Some(map) = v.as_object() {
        if map.len() != 1 {
            return Err(invalid());
        }
        let n = map.get("number").ok_or_else(invalid)?;
        if !n.is_string() {
            return Err(invalid());
        }
        return Ok(n);
    }
    Ok(v)
}
impl Column {
    fn convert(&self, v: &Value) -> numeric::Res<(Value, Option<Num>)> {
        if v.is_null() {
            return Ok((Value::Null, None));
        }
        let raw = || v.as_str().ok_or("TYPE_ERROR");
        let n = match &self.data {
            Data::Int(_) => Num::input(numeric::integer(raw()?)?.into(), 0),
            Data::Decimal(p, k, _) => Num::input(numeric::coefficient(raw()?, *p, *k)?, *k),
            Data::Other(_) => {
                match self.ty.as_str() {
                    "boolean" if v.is_boolean() => (),
                    "date" if format::date(raw()?) => (),
                    "string" if v.is_string() && !raw()?.contains('\r') => (),
                    _ => return Err("INVALID_VALUE"),
                }
                return Ok((v.clone(), v.as_bool().map(|b| Num::input(i128::from(b), 0))));
            }
        };
        Ok((Value::String(n.render()), Some(n)))
    }
}
impl Session {
    pub fn new(book: Book, access: Access) -> Result<Self> {
        let revision = tag(&book.encode());
        let graph = Graph::new(&book);
        let cache = book.cache().map_err(|e| {
            if access.details {
                e
            } else {
                err("CALCULATION_ERROR")
            }
        })?;
        let keys = (0..book.rows)
            .map(|i| (book.cols[book.key].json(i), i))
            .collect();
        Ok(Self {
            book,
            graph,
            cache,
            keys,
            access,
            revision,
        })
    }
    pub fn revision(&self) -> &str {
        &self.revision
    }
    pub(crate) fn col(&self, name: &str) -> Result<usize> {
        (0..self.book.end())
            .find(|&i| self.book.field(i) == name)
            .ok_or_else(|| err("INVALID_REFERENCE"))
    }
    pub(crate) fn lookup(&self, key: &Value) -> Result<usize> {
        let canonical = self.book.cols[self.book.key]
            .convert(key)
            .map_err(|_| err("INVALID_KEY"))?
            .0;
        self.keys
            .get(&canonical)
            .copied()
            .ok_or_else(|| err("NOT_FOUND"))
    }
    pub(crate) fn number(&self, r: usize, f: usize, t: &Trial) -> Option<Num> {
        let b = &self.book;
        if f >= b.end() {
            return Some(*t.totals.get(&f).unwrap_or(&self.cache.totals[f - b.end()]));
        }
        if f >= b.cols.len() {
            return Some(
                *t.computed
                    .get(&(r, f))
                    .unwrap_or(&self.cache.columns[f - b.cols.len()][r]),
            );
        }
        if let Some((_, n)) = t.inputs.get(&r).and_then(|row| row.get(&f)) {
            return *n;
        }
        b.cols[f].number(r)
    }
    pub(crate) fn value(&self, r: usize, f: usize, t: &Trial) -> Value {
        if f < self.book.cols.len() {
            return t
                .inputs
                .get(&r)
                .and_then(|row| row.get(&f))
                .map_or_else(|| self.book.cols[f].json(r), |(v, _)| v.clone());
        }
        self.book.display(f, self.number(r, f, t).unwrap())
    }
    pub(crate) fn numeric(&self, f: usize) -> bool {
        f >= self.book.end() || self.book.plan.types[f].is_some()
    }
    pub(crate) fn predicate(&self, f: usize, v: &Value) -> Result<Predicate> {
        if v.is_null() {
            return Ok(Predicate::Missing);
        }
        if self.numeric(f) {
            let expected =
                Num::literal(unwrap_value(v)?.as_str().ok_or_else(invalid)?).map_err(err)?;
            Ok(Predicate::Number(expected))
        } else {
            if f >= self.book.cols.len() {
                return v
                    .as_bool()
                    .map(|x| Predicate::Other(json!(x)))
                    .ok_or_else(invalid);
            }
            let (expected, _) = self.book.cols[f].convert(v).map_err(err)?;
            Ok(Predicate::Other(expected))
        }
    }
    pub(crate) fn matches(&self, r: usize, f: usize, v: &Predicate) -> bool {
        let t = Trial::default();
        match v {
            Predicate::Missing => self.value(r, f, &t).is_null(),
            Predicate::Number(n) => self.number(r, f, &t).is_some_and(|x| x.compare(*n).is_eq()),
            Predicate::Other(expected) if f >= self.book.cols.len() => {
                self.value(r, f, &t) == *expected
            }
            Predicate::Other(expected) => {
                matches!(&self.book.cols[f].data,Data::Other(values) if &values[r]==expected)
            }
        }
    }
    pub(crate) fn trial(&self, q: &Value) -> Result<Trial> {
        if !(self.access.details && self.access.summaries && self.access.preview) {
            return Err(err("FORBIDDEN"));
        }
        if text(q, "baseRevision")? != self.revision {
            return Err(err("VERSION_CONFLICT"));
        }
        let changes = q["changes"].as_array().ok_or_else(invalid)?;
        if changes.is_empty() {
            return Err(invalid());
        }
        if changes.len() > 1000 {
            return Err(limit());
        }
        let mut t = Trial::default();
        let mut seen = std::collections::HashSet::new();
        for change in changes {
            only(change, &["sheet", "key", "field", "expect", "set"])?;
            if change.get("sheet").is_some_and(|s| s != &self.book.name) {
                return Err(err("NOT_FOUND"));
            }
            let row = self.lookup(change.get("key").ok_or_else(invalid)?)?;
            let name = text(change, "field")?;
            if self.book.sums.iter().any(|s| s.name == name) {
                return Err(err("READ_ONLY"));
            }
            let f = self.col(name)?;
            if f == self.book.key || f >= self.book.cols.len() {
                return Err(err("READ_ONLY"));
            }
            if !seen.insert((row, f)) {
                return Err(err("DUPLICATE_CHANGE"));
            }
            let expected = change.get("expect").ok_or_else(invalid)?;
            if !self.matches(row, f, &self.predicate(f, expected)?) {
                return Err(json!({"code":"EXPECT_MISMATCH","key":change["key"],"field":name}));
            }
            let set = change.get("set").ok_or_else(invalid)?;
            let input = if self.numeric(f) {
                unwrap_value(set)?
            } else {
                set
            };
            let cell = self.book.cols[f]
                .convert(input)
                .map_err(|code| json!({"code":code,"key":change["key"],"field":name}))?;
            if cell.0 != self.book.cols[f].json(row) {
                t.inputs.entry(row).or_default().insert(f, cell);
            }
        }
        self.recalc(&mut t)?;
        Ok(t)
    }
    pub fn request(&self, q: &Value) -> Result<Value> {
        if q.to_string().len() > 1048576 {
            return Err(limit());
        }
        let op = text(q, "op")?;
        let mut allowed = vec!["op", "sheet", "book", "revision", "maxBytes"];
        match op {
            "distinct" => allowed.extend(["field", "limit"]),
            "profile" => allowed.extend(["fields", "limit"]),
            "find" | "read" => {
                allowed.extend(["fields", "filter", "key", "limit", "cursor", "unique"])
            }
            "preview" => allowed.extend(["baseRevision", "changes", "limit", "cursor"]),
            "explain" => allowed.extend([
                "key",
                "field",
                "summary",
                "depth",
                "baseRevision",
                "changes",
            ]),
            "describe" => (),
            _ => return Err(err("UNSUPPORTED_OPERATION")),
        }
        only(q, &allowed)?;
        if ["sheet", "book"]
            .iter()
            .any(|k| q.get(k).is_some_and(|s| s != &self.book.name))
        {
            return Err(err("NOT_FOUND"));
        }
        if q.get("revision").is_some_and(|r| r != &self.revision) {
            return Err(err("VERSION_CONFLICT"));
        }
        let bytes = bounded(q, "maxBytes", 262144, 1048576)?;
        let mut out = json!({"sheet":self.book.name,"revision":self.revision});
        match op {
            "describe" => self.describe(&mut out)?,
            "profile" | "distinct" => self.discover(q, &mut out, bytes)?,
            "find" | "read" => self.find(q, &mut out, bytes)?,
            "preview" => self.preview(q, &mut out, bytes, &self.trial(q)?)?,
            "explain" => {
                let t = if q.get("changes").is_some() || q.get("baseRevision").is_some() {
                    self.trial(q)?
                } else {
                    Trial::default()
                };
                self.explain(q, &mut out, &t)?
            }
            _ => unreachable!(),
        }
        if out.to_string().len() > bytes {
            return Err(limit());
        }
        Ok(out)
    }
}

pub(crate) enum Predicate {
    Missing,
    Number(Num),
    Other(Value),
}
