use super::*;
use crate::service::{err, invalid, limit, only};
fn emit(out: &mut String, v: Value) {
    match v {
        Value::Null => (),
        Value::String(s) if s.is_empty() || s.contains(['"', ',', '\n']) || s.starts_with('@') => {
            out.push('"');
            out.push_str(&s.replace('"', "\"\""));
            out.push('"')
        }
        Value::String(s) => out.push_str(&s),
        _ => out.push_str(&v.to_string()),
    }
}
impl Reader<'_> {
    fn csv_record(&mut self) -> Result<Vec<Value>> {
        let mut row = vec![];
        self.pos.record += 1;
        loop {
            let (v, q, more) = self.field("")?;
            row.push(if v.is_empty() && !q {
                Value::Null
            } else {
                Value::String(v)
            });
            if row.len() > 512 {
                return Err(limit());
            }
            if !more {
                break;
            }
        }
        Ok(row)
    }
}
/// Ordinary CSV is data only. Re-quote directives before handing off to the sheet parser.
pub fn import_csv(bytes: &[u8], schema: &Value) -> Result<Book> {
    if bytes.len() > MAX_BYTES {
        return Err(limit());
    }
    only(schema, &["sheet", "primary", "types", "generateKey"])?;
    let text = std::str::from_utf8(bytes.strip_prefix(&[239, 187, 191]).unwrap_or(bytes))
        .map_err(|_| err("INVALID_UTF8"))?
        .replace("\r\n", "\n");
    if text.contains('\r') {
        return Err(err("INVALID_CSV"));
    }
    let mut reader = Reader {
        rest: &text,
        pos: Pos {
            section: "csv",
            line: 1,
            col: 1,
            record: 0,
        },
    };
    let mut names = vec![];
    for field in reader.csv_record()? {
        let name = field
            .as_str()
            .filter(|s| ident(s))
            .ok_or_else(|| err("INVALID_NAME"))?;
        names.push(name.to_owned())
    }
    let sheet = schema
        .get("sheet")
        .map_or(Some("data"), Value::as_str)
        .filter(|s| ident(s))
        .ok_or_else(invalid)?;
    let generate = schema
        .get("generateKey")
        .map_or(Some(false), Value::as_bool)
        .ok_or_else(invalid)?;
    let primary = if generate {
        if schema.get("primary").is_some() {
            return Err(invalid());
        }
        let mut key = "_id".to_owned();
        while names.contains(&key) {
            key.push('_')
        }
        key
    } else {
        schema["primary"]
            .as_str()
            .map(str::to_owned)
            .filter(|k| names.contains(k))
            .ok_or_else(|| err("INVALID_KEY"))?
    };
    let types = schema.get("types").cloned().unwrap_or(json!({}));
    if types
        .as_object()
        .ok_or_else(invalid)?
        .keys()
        .any(|k| !names.contains(k))
    {
        return Err(err("INVALID_REFERENCE"));
    }
    let mut doc =
        format!("@version 0.2\n@calculation decimal-v1\n@sheet {sheet}\n@mode table\n@schema\n");
    if generate {
        doc.push_str(&format!("{primary}:string:primary\n"))
    }
    for name in &names {
        let ty = types
            .get(name)
            .map_or(Some("string"), Value::as_str)
            .ok_or_else(invalid)?;
        if !matches!(ty, "integer" | "string" | "boolean" | "date") && precision(ty).is_none() {
            return Err(err("INVALID_SCHEMA"));
        }
        doc.push_str(&format!(
            "{name}:{ty}{}\n",
            if *name == primary { ":primary" } else { "" }
        ))
    }
    doc.push_str("@data\n");
    while !reader.rest.is_empty() {
        let fields = reader.csv_record()?;
        if fields.len() != names.len() {
            return Err(reader
                .pos
                .err("COLUMN_COUNT", "", "wrong number of CSV columns"));
        }
        if generate {
            use std::hash::BuildHasher;
            let random = std::collections::hash_map::RandomState::new();
            doc.push_str(&format!(
                "{:016x}{:016x},",
                random.hash_one(0),
                random.hash_one(1)
            ));
        }
        for (i, v) in fields.into_iter().enumerate() {
            if i > 0 {
                doc.push(',')
            }
            emit(&mut doc, v)
        }
        doc.push('\n');
        if doc.len() > MAX_BYTES {
            return Err(limit());
        }
    }
    parse(doc.as_bytes())
}
impl Book {
    pub fn export_csv(&self, path: &Path, results: bool, safe: bool) -> Result<Value> {
        let cache = if results { Some(self.cache()?) } else { None };
        let end = if results { self.end() } else { self.cols.len() };
        let mut out = (0..end)
            .map(|f| self.field(f))
            .collect::<Vec<_>>()
            .join(",");
        out.push('\n');
        let mut escaped = 0;
        let mut risky = 0;
        for row in 0..self.rows {
            for f in 0..end {
                if f > 0 {
                    out.push(',')
                }
                let v = if f < self.cols.len() {
                    self.cols[f].json(row)
                } else {
                    self.display(f, cache.as_ref().unwrap().columns[f - self.cols.len()][row])
                };
                if f < self.cols.len()
                    && self.cols[f].ty == "string"
                    && v.as_str().is_some_and(|s| {
                        s.trim_start().starts_with(['=', '+', '-', '@'])
                            || s.starts_with(['\t', '\n'])
                    })
                {
                    risky += 1;
                    if safe {
                        emit(&mut out, Value::String(format!("'{}", v.as_str().unwrap())));
                        escaped += 1;
                        continue;
                    }
                }
                emit(&mut out, v);
            }
            out.push('\n');
            if out.len() > 64 * 1024 * 1024 {
                return Err(limit());
            }
        }
        let mut tmp = tempfile::NamedTempFile::new_in(path.parent().unwrap_or(Path::new(".")))
            .map_err(io_error)?;
        tmp.write_all(out.as_bytes()).map_err(io_error)?;
        tmp.as_file().sync_all().map_err(io_error)?;
        let tmp = tmp.into_temp_path();
        if std::fs::read(&tmp).map_err(io_error)? != out.as_bytes() {
            return Err(err("VERIFY_FAILED"));
        }
        tmp.persist(path).map_err(|e| io_error(e.error))?;
        Ok(
            json!({"format":"csv","results":results,"safe":safe,"escaped":escaped,"formulaLike":risky,"losses":["types","primaryKey","formulas","summaries","history"]}),
        )
    }
}
