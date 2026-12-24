mod storage;
pub use format::import_csv;
pub use storage::Store;
mod dependency;
mod query;
mod service;
pub use service::{Access, Session};
mod format;
mod formula;
pub mod numeric;
pub use format::parse;
use numeric::{Engine, Num};
use serde_json::{Value, json};
use std::{io::Write, path::Path};
pub type Result<T> = std::result::Result<T, Value>;
#[derive(Clone, Copy)]
struct Pos {
    section: &'static str,
    line: usize,
    col: usize,
    record: usize,
}
impl Pos {
    fn err(self, code: &str, field: &str, reason: &str) -> Value {
        json!({"code":code,"section":self.section,"line":self.line,"column":self.col,"record":self.record,"field":field,"reason":reason})
    }
}
enum Data {
    Int(Vec<i64>),
    Decimal(u8, u8, Vec<i128>),
    Other(Vec<Value>),
}
struct Column {
    name: String,
    ty: String,
    data: Data,
    missing: Vec<u64>,
}
impl Column {
    fn numeric(&self) -> bool {
        !matches!(self.data, Data::Other(_))
    }
    fn number(&self, i: usize) -> Option<Num> {
        if self.missing[i / 64] & (1 << (i % 64)) != 0 {
            return None;
        }
        match &self.data {
            Data::Int(v) => Some(Num::input(v[i].into(), 0)),
            Data::Decimal(_, k, v) => Some(Num::input(v[i], *k)),
            Data::Other(v) => v[i].as_bool().map(|b| Num::input(i128::from(b), 0)),
        }
    }
    fn json(&self, i: usize) -> Value {
        match &self.data {
            Data::Other(v) => v[i].clone(),
            _ => self
                .number(i)
                .map_or(Value::Null, |n| Value::String(n.render())),
        }
    }
}
struct Rule {
    name: String,
    expr: String,
    pos: Pos,
}
pub struct Book {
    name: String,
    cols: Vec<Column>,
    key: usize,
    rows: usize,
    rules: Vec<Rule>,
    sums: Vec<Rule>,
    plan: formula::Plan,
}
pub fn io_error(e: std::io::Error) -> Value {
    json!({"code":"IO_ERROR","reason":e.to_string()})
}
pub fn load(path: &Path) -> Result<Book> {
    use std::io::Read;
    let mut buf = Vec::new();
    std::fs::File::open(path)
        .map_err(io_error)?
        .take(format::MAX_BYTES as u64 + 1)
        .read_to_end(&mut buf)
        .map_err(io_error)?;
    parse(&buf)
}
impl Book {
    pub fn sheet(&self) -> &str {
        &self.name
    }
    pub fn row_count(&self) -> usize {
        self.rows
    }
    pub fn save_as(&self, path: &Path) -> Result<()> {
        let expected = self.calculate()?;
        let bytes = self.encode();
        let mut temp = tempfile::NamedTempFile::new_in(path.parent().unwrap_or(Path::new(".")))
            .map_err(io_error)?;
        temp.write_all(bytes.as_bytes()).map_err(io_error)?;
        temp.as_file().sync_all().map_err(io_error)?;
        let temp = temp.into_temp_path();
        let check = load(&temp)?;
        if check.encode() != bytes || check.calculate()? != expected {
            return Err(json!({"code":"VERIFY_FAILED","reason":"roundtrip mismatch"}));
        }
        temp.persist(path).map_err(|e| io_error(e.error))
    }
}

#[cfg(test)]
mod random_tests;
