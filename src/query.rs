use super::*;
use dependency::Trial;
use service::*;

/// A cursor identifies a page of one immutable query, excluding transport limits.
struct Page {
    token: String,
    start: usize,
    count: usize,
    limit: usize,
    remaining: usize,
    entries: Vec<(&'static str, Value)>,
}
impl Page {
    fn new(s: &Session, q: &Value, bytes: usize) -> Result<Self> {
        let mut identity = q.clone();
        let obj = identity.as_object_mut().unwrap();
        for k in ["cursor", "limit", "maxBytes"] {
            obj.remove(k);
        }
        let token = tag(&format!("{}{}", s.revision, identity));
        let start = if let Some(c) = q.get("cursor") {
            c.as_str()
                .and_then(|x| x.split_once(':'))
                .filter(|(id, _)| *id == token)
                .and_then(|(_, n)| n.parse().ok())
                .ok_or_else(|| err("INVALID_CURSOR"))?
        } else {
            0
        };
        Ok(Self {
            token,
            start,
            count: 0,
            limit: bounded(q, "limit", 100, 1000)?,
            remaining: bytes,
            entries: vec![],
        })
    }
    fn push(&mut self, k: &'static str, make: impl FnOnce() -> Value) {
        self.count += 1;
        if self.count <= self.start || self.entries.len() >= self.limit || self.remaining == 0 {
            return;
        }
        let v = make();
        let len = v.to_string().len() + 1;
        if self.remaining < len {
            self.remaining = 0;
            return;
        }
        self.remaining -= len;
        self.entries.push((k, v))
    }
    fn finish(mut self, out: &mut Value, bytes: usize) -> Result<()> {
        if self.start > 0 && self.start >= self.count {
            return Err(err("INVALID_CURSOR"));
        }
        out["total"] = json!(self.count);
        loop {
            let next = self.start + self.entries.len();
            let more = next < self.count;
            out["truncated"] = json!(more);
            out["nextCursor"] = if more {
                json!(format!("{}:{next}", self.token))
            } else {
                Value::Null
            };
            if more && self.entries.is_empty() {
                return Err(limit());
            }
            let mut size = out.to_string().len();
            let mut previous = None;
            for (k, v) in &self.entries {
                size += v.to_string().len() + usize::from(previous == Some(k));
                previous = Some(k);
            }
            if size <= bytes {
                for (k, v) in self.entries {
                    out[k].as_array_mut().unwrap().push(v)
                }
                return Ok(());
            }
            if self.entries.pop().is_none() {
                return Err(limit());
            }
        }
    }
}
impl Session {
    pub(crate) fn describe(&self, out: &mut Value) -> Result<()> {
        let b = &self.book;
        let a = self.access;
        if !a.details && !a.summaries {
            return Err(err("FORBIDDEN"));
        }
        let mut ops = vec!["describe", "explain"];
        if a.details {
            ops.extend(["find", "read", "distinct", "profile"]);
            out["primaryKey"] = json!(b.field(b.key));
            out["records"] = json!(b.rows);
            let mut fields:Vec<_>=b.cols.iter().map(|c|json!({"name":c.name,"type":c.ty,"writable":c.name!=b.field(b.key)&&a.preview&&a.summaries})).collect();
            fields.extend(
                b.rules
                    .iter()
                    .map(|r| json!({"name":r.name,"formula":r.expr,"writable":false})),
            );
            out["fields"] = Value::Array(fields);
        }
        if a.summaries {
            let mut sums = json!({});
            for (i, r) in b.sums.iter().enumerate() {
                sums[&r.name] = json!(self.cache.totals[i].render())
            }
            out["summaries"] = sums
        }
        if a.details && a.summaries && a.preview {
            ops.push("preview")
        }
        out["operations"] = json!(ops);
        out["calculation"] = json!("decimal-v1");
        out["format"] = json!("0.2");
        Ok(())
    }
    pub(crate) fn discover(&self, q: &Value, out: &mut Value, mut bytes: usize) -> Result<()> {
        if !self.access.details {
            return Err(err("FORBIDDEN"));
        }
        let cap = bounded(q, "limit", 32, 256)?;
        let exact = q["op"] == "distinct";
        let fields = if exact {
            std::slice::from_ref(&q["field"])
        } else {
            q["fields"].as_array().ok_or_else(invalid)?.as_slice()
        };
        if fields.is_empty() {
            return Err(invalid());
        }
        if fields.len() > 32 {
            return Err(limit());
        }
        let mut cols = Vec::new();
        for field in fields {
            let col = self.col(field.as_str().ok_or_else(invalid)?)?;
            if cols.contains(&col) {
                return Err(invalid());
            }
            cols.push(col);
        }
        out["records"] = json!(self.book.rows);
        let trial = Trial::default();
        for col in cols {
            let mut seen = std::collections::HashSet::new();
            let mut values = Vec::new();
            let mut complete = true;
            for row in 0..self.book.rows {
                let value = self.value(row, col, &trial);
                if seen.contains(&value) {
                    continue;
                }
                // Only an additional distinct value proves incompleteness.
                if values.len() == cap {
                    if exact {
                        return Err(limit());
                    }
                    complete = false;
                    break;
                }
                bytes = bytes
                    .checked_sub(value.to_string().len())
                    .ok_or_else(limit)?;
                seen.insert(value.clone());
                values.push(value);
            }
            if exact {
                out["values"] = Value::Array(values);
            } else {
                out["fields"][self.book.field(col)] = json!({"values":values,"complete":complete});
            }
        }
        Ok(())
    }
    pub(crate) fn find(&self, q: &Value, out: &mut Value, bytes: usize) -> Result<()> {
        if !self.access.details {
            return Err(err("FORBIDDEN"));
        }
        let b = &self.book;
        let unique = match q.get("unique") {
            None => false,
            Some(x) => x.as_bool().ok_or_else(invalid)?,
        };
        let mut fields = vec![b.key];
        if let Some(list) = q.get("fields") {
            if list.as_array().ok_or_else(invalid)?.len() > 512 {
                return Err(limit());
            }
            for name in list.as_array().ok_or_else(invalid)? {
                let f = self.col(name.as_str().ok_or_else(invalid)?)?;
                if !fields.contains(&f) {
                    fields.push(f)
                }
            }
        }
        let mut filters = vec![];
        let mut key = q.get("key");
        if let Some(filter) = q.get("filter") {
            for (name, v) in filter.as_object().ok_or_else(invalid)? {
                let f = self.col(name)?;
                if f == b.key {
                    if key.replace(v).is_some() {
                        return Err(invalid());
                    }
                } else {
                    filters.push((f, self.predicate(f, v)?))
                }
            }
        }
        let mut page = Page::new(self, q, bytes)?;
        let mut add = |r: usize| -> Result<()> {
            for (f, v) in &filters {
                if !self.matches(r, *f, v) {
                    return Ok(());
                }
            }
            page.push("rows", || {
                let mut row = json!({});
                for &i in &fields {
                    row[b.field(i)] = self.value(r, i, &Trial::default())
                }
                row
            });
            Ok(())
        };
        if let Some(k) = key {
            match self.lookup(k) {
                Ok(r) => add(r)?,
                Err(e) if e["code"] == "NOT_FOUND" && q["op"] == "find" => (),
                Err(e) => return Err(e),
            }
        } else {
            if q["op"] == "read" {
                return Err(invalid());
            }
            for r in 0..b.rows {
                add(r)?
            }
        }
        out["rows"] = json!([]);
        if unique && page.count > 1 {
            out["code"] = json!("AMBIGUOUS_MATCH");
            page.finish(out, bytes)?;
            return Err(out.take());
        }
        if unique && page.count == 0 {
            return Err(err("NOT_FOUND"));
        }
        page.finish(out, bytes)
    }
    fn diff(&self, r: usize, f: usize, t: &Trial) -> Value {
        let b = &self.book;
        let mut entry = if f >= b.end() {
            json!({"summary":b.field(f)})
        } else {
            json!({"key":b.cols[b.key].json(r),"field":b.field(f)})
        };
        entry["before"] = self.value(r, f, &Trial::default());
        entry["after"] = self.value(r, f, t);
        if self.numeric(f)
            && let (Some(before), Some(after)) =
                (self.number(r, f, &Trial::default()), self.number(r, f, t))
        {
            match (Engine {
                auto: true,
                ..Default::default()
            })
            .binary('-', after, before)
            {
                Ok(delta) => entry["delta"] = json!(delta.render()),
                Err(reason) => entry["deltaError"] = json!(reason),
            }
        }
        entry
    }
    pub(crate) fn preview(
        &self,
        q: &Value,
        out: &mut Value,
        bytes: usize,
        t: &Trial,
    ) -> Result<()> {
        let mut page = Page::new(self, q, bytes)?;
        out["baseRevision"] = json!(self.revision);
        out["previewId"] = json!(format!(
            "p-{}",
            tag(&format!("{}{}", self.revision, q["changes"]))
        ));
        out["direct"] = json!([]);
        out["derived"] = json!([]);
        out["errors"] = json!([]);
        for (&r, fields) in &t.inputs {
            for &f in fields.keys() {
                page.push("direct", || self.diff(r, f, t))
            }
        }
        let direct = page.count;
        for &(r, f) in t.computed.keys() {
            if self.value(r, f, t) != self.value(r, f, &Trial::default()) {
                page.push("derived", || self.diff(r, f, t))
            }
        }
        for &f in t.totals.keys() {
            if self.value(0, f, t) != self.value(0, f, &Trial::default()) {
                page.push("derived", || self.diff(0, f, t))
            }
        }
        out["counts"] = json!({"direct":direct,"derived":page.count-direct,"recomputedCells":t.computed.len(),"recomputedSummaries":t.totals.len(),"affectedRows":t.inputs.len()});
        page.finish(out, bytes)
    }
    pub(crate) fn explain(&self, q: &Value, out: &mut Value, t: &Trial) -> Result<()> {
        let b = &self.book;
        let depth = bounded(q, "depth", 1, 8)?;
        let summary = q.get("summary").is_some();
        if summary == q.get("field").is_some() {
            return Err(invalid());
        }
        if (summary && !self.access.summaries)
            || (!self.access.details && (!summary || q.get("key").is_some()))
        {
            return Err(err("FORBIDDEN"));
        }
        let f = if summary {
            let name = text(q, "summary")?;
            b.end()
                + b.sums
                    .iter()
                    .position(|s| s.name == name)
                    .ok_or_else(|| err("INVALID_REFERENCE"))?
        } else {
            self.col(text(q, "field")?)?
        };
        let row = q.get("key").map(|key| self.lookup(key)).transpose()?;
        if row.is_none() && !summary {
            return Err(invalid());
        }
        out["explanation"] = self.expand(
            row,
            f,
            t,
            depth,
            &mut 512,
            &mut bounded(q, "maxBytes", 262144, 1048576)?,
        )?;
        Ok(())
    }
    fn expand(
        &self,
        row: Option<usize>,
        f: usize,
        t: &Trial,
        depth: usize,
        budget: &mut usize,
        bytes: &mut usize,
    ) -> Result<Value> {
        *budget = budget.checked_sub(1).ok_or_else(limit)?;
        let b = &self.book;
        let mut obj = self.diff(row.unwrap_or(0), f, t);
        obj["value"] = obj["after"].clone();
        *bytes = bytes.checked_sub(obj.to_string().len()).ok_or_else(limit)?;
        if !self.access.details {
            return Ok(obj);
        }
        if f >= b.cols.len() {
            obj["formula"] = if f >= b.end() {
                json!(b.sums[f - b.end()].expr)
            } else {
                json!(b.rules[f - b.cols.len()].expr)
            };
            if depth == 0 {
                obj["expandable"] = json!(true)
            } else {
                let mut deps = vec![];
                for &parent in &self.graph.parents[f] {
                    deps.push(if row.is_some() {
                        self.expand(row, parent, t, depth - 1, budget, bytes)?
                    } else {
                        json!({"column":b.field(parent),"records":b.rows,"scope":"all"})
                    })
                }
                obj["inputs"] = Value::Array(deps)
            }
        }
        Ok(obj)
    }
}
