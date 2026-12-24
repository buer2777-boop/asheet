use super::*;
use std::collections::HashSet;
pub const MAX_BYTES: usize = 32 * 1024 * 1024;
pub fn ident(s: &str) -> bool {
    !s.is_empty()
        && s.chars().enumerate().all(|(i, c)| {
            c == '_'
                || c.is_ascii_alphabetic()
                || ('\u{3400}'..='\u{9fff}').contains(&c)
                || (i > 0 && c.is_ascii_digit())
        })
        && !matches!(
            s.to_ascii_uppercase().as_str(),
            "SUM" | "IF" | "ROUND" | "MIN" | "MAX" | "AVERAGE" | "COUNT" | "AND" | "OR"
        )
}
struct Reader<'a> {
    rest: &'a str,
    pos: Pos,
}
impl<'a> Reader<'a> {
    fn line(&mut self) -> &'a str {
        let (s, rest) = self.rest.split_once('\n').unwrap_or((self.rest, ""));
        self.rest = rest;
        self.pos.line += 1;
        s
    }
    fn bump(&mut self) -> Option<char> {
        let c = self.rest.chars().next()?;
        self.rest = &self.rest[c.len_utf8()..];
        if c == '\n' {
            self.pos.line += 1;
            self.pos.col = 1
        } else {
            self.pos.col += 1
        }
        Some(c)
    }
    fn field(&mut self, name: &str) -> Result<(String, bool, bool)> {
        let quoted = self.rest.starts_with('"');
        let mut s = String::new();
        if quoted {
            self.bump();
            loop {
                match self.bump() {
                    None => {
                        return Err(self
                            .pos
                            .err("INVALID_CSV", name, "unterminated quoted field"));
                    }
                    Some('"') if self.rest.starts_with('"') => {
                        self.bump();
                        s.push('"')
                    }
                    Some('"') => break,
                    Some(c) => s.push(c),
                }
            }
        } else {
            while !self.rest.is_empty() && !self.rest.starts_with([',', '\n', '"']) {
                s.push(self.bump().unwrap())
            }
        }
        if !self.rest.is_empty() && !self.rest.starts_with([',', '\n']) {
            return Err(self.pos.err(
                "INVALID_CSV",
                name,
                "unexpected quote or trailing character",
            ));
        }
        Ok((s, quoted, self.bump() == Some(',')))
    }
    fn body(&self) -> bool {
        !self.rest.is_empty() && !self.rest.starts_with('@')
    }
    fn rules(&mut self, section: &'static str, names: &mut HashSet<String>) -> Result<Vec<Rule>> {
        self.pos.section = section;
        self.pos.record = 0;
        let mut rules = vec![];
        if self.rest.lines().next() != Some(section) {
            return Ok(rules);
        }
        self.line();
        while self.body() {
            let mut pos = self.pos;
            let line = self.line();
            let (name, expr) = line
                .split_once('=')
                .ok_or_else(|| pos.err("INVALID_FORMULA", "", "expected name = expression"))?;
            let name = name.trim();
            register(name, names, pos)?;
            pos.col = line.chars().count() - expr.trim_start().chars().count() + 1;
            rules.push(Rule {
                name: name.into(),
                expr: expr.trim().into(),
                pos,
            });
        }
        if rules.is_empty() {
            return Err(self.pos.err("INVALID_SECTION", "", "empty rule section"));
        }
        Ok(rules)
    }
}
fn register(s: &str, names: &mut HashSet<String>, p: Pos) -> Result<()> {
    if !ident(s) {
        return Err(p.err("INVALID_NAME", s, "invalid or reserved name"));
    }
    if !names.insert(s.into()) {
        return Err(p.err("DUPLICATE_NAME", s, "duplicate declaration"));
    }
    if names.len() > 512 {
        return Err(p.err("LIMIT_EXCEEDED", s, "too many fields"));
    }
    Ok(())
}
fn precision(t: &str) -> Option<(u8, u8)> {
    let (p, s) = t
        .strip_prefix("decimal(")?
        .strip_suffix(')')?
        .split_once(',')?;
    if !p.bytes().chain(s.bytes()).all(|c| c.is_ascii_digit()) {
        return None;
    }
    let (p, s) = (p.parse().ok()?, s.parse().ok()?);
    (p <= 34 && p > 0 && s <= p).then_some((p, s))
}
pub(super) fn date(s: &str) -> bool {
    if s.len() != 10
        || !s.bytes().enumerate().all(|(i, c)| {
            if i == 4 || i == 7 {
                c == b'-'
            } else {
                c.is_ascii_digit()
            }
        })
    {
        return false;
    }
    let y = s[..4].parse::<u32>().unwrap();
    let d = s[8..].parse::<u32>().unwrap();
    let leap = y.is_multiple_of(4) && (!y.is_multiple_of(100) || y.is_multiple_of(400));
    let max = match &s[5..7] {
        "02" => 28 + u32::from(leap),
        "04" | "06" | "09" | "11" => 30,
        "01" | "03" | "05" | "07" | "08" | "10" | "12" => 31,
        _ => 0,
    };
    y > 0 && d > 0 && d <= max
}
impl Column {
    fn push(&mut self, s: String, q: bool) -> numeric::Res<()> {
        let missing = s.is_empty() && !q;
        let index = match &self.data {
            Data::Int(v) => v.len(),
            Data::Decimal(_, _, v) => v.len(),
            Data::Other(v) => v.len(),
        };
        if index.is_multiple_of(64) {
            self.missing.push(0)
        }
        if missing {
            self.missing[index / 64] |= 1 << (index % 64)
        }
        match &mut self.data {
            Data::Int(v) => v.push(if missing { 0 } else { numeric::integer(&s)? }),
            Data::Decimal(p, k, v) => v.push(if missing {
                0
            } else {
                numeric::coefficient(&s, *p, *k)?
            }),
            Data::Other(v) => v.push(if missing {
                Value::Null
            } else {
                match self.ty.as_str() {
                    "string" => Value::String(s),
                    "date" if date(&s) => Value::String(s),
                    "boolean" => Value::Bool(s.parse().map_err(|_| "INVALID_VALUE")?),
                    _ => return Err("INVALID_VALUE"),
                }
            }),
        }
        Ok(())
    }
}
pub fn parse(bytes: &[u8]) -> Result<Book> {
    let start = Pos {
        section: "header",
        line: 1,
        col: 1,
        record: 0,
    };
    if bytes.len() > MAX_BYTES {
        return Err(start.err("LIMIT_EXCEEDED", "", "file exceeds 32 MiB"));
    }
    let text = std::str::from_utf8(bytes)
        .map_err(|e| {
            let valid = std::str::from_utf8(&bytes[..e.valid_up_to()]).unwrap();
            Pos {
                line: valid.matches('\n').count() + 1,
                col: valid.rsplit('\n').next().unwrap().chars().count() + 1,
                ..start
            }
            .err("INVALID_UTF8", "", &e.to_string())
        })?
        .replace("\r\n", "\n");
    if let Some((before, _)) = text.split_once('\r') {
        return Err(Pos {
            line: before.matches('\n').count() + 1,
            ..start
        }
        .err("INVALID_CSV", "", "bare carriage return"));
    }
    let mut r = Reader {
        rest: &text,
        pos: start,
    };
    let mut name = String::new();
    for (header, code) in [
        ("@version 0.2", "UNSUPPORTED_VERSION"),
        ("@calculation decimal-v1", "UNSUPPORTED_CALCULATION"),
        ("@sheet ", "INVALID_NAME"),
        ("@mode table", "UNSUPPORTED_MODE"),
        ("@schema", "INVALID_SECTION"),
    ] {
        let p = r.pos;
        let line = r.line();
        if header == "@sheet " {
            name = line.strip_prefix(header).unwrap_or("").into();
            if !ident(&name) {
                return Err(p.err(code, &name, "expected valid sheet name"));
            }
        } else if line != header {
            return Err(p.err(code, "", &format!("expected {header}")));
        }
    }
    r.pos.section = "@schema";
    let mut cols = vec![];
    let mut names = HashSet::new();
    let mut key = None;
    while r.body() {
        let p = r.pos;
        let line = r.line();
        let (n, t) = line
            .split_once(':')
            .ok_or_else(|| p.err("INVALID_SCHEMA", "", "expected name:type"))?;
        register(n, &mut names, p)?;
        let ty = if let Some(t) = t.strip_suffix(":primary") {
            if key.replace(cols.len()).is_some() {
                return Err(p.err("INVALID_KEY", n, "multiple primary keys"));
            }
            t
        } else {
            t
        };
        let data = match ty {
            "integer" => Data::Int(vec![]),
            "string" | "boolean" | "date" => Data::Other(vec![]),
            _ if ty.starts_with("decimal") => {
                let (prec, k) = precision(ty).ok_or_else(|| {
                    p.err("INVALID_DECIMAL_TYPE", n, "invalid precision or scale")
                })?;
                Data::Decimal(prec, k, vec![])
            }
            _ => return Err(p.err("INVALID_SCHEMA", n, "unknown type")),
        };
        cols.push(Column {
            name: n.into(),
            ty: ty.into(),
            data,
            missing: vec![],
        });
    }
    let key = key.ok_or_else(|| r.pos.err("INVALID_KEY", "", "primary key required"))?;
    let pos = r.pos;
    if r.line() != "@data" {
        return Err(pos.err("INVALID_SECTION", "", "expected @data"));
    }
    r.pos.section = "@data";
    let mut keys = HashSet::new();
    let mut rows = 0;
    while r.body() {
        r.pos.record += 1;
        if r.pos.record * cols.len() > 2_000_000 {
            return Err(r.pos.err("LIMIT_EXCEEDED", "", "too many cells"));
        }
        let mut raw = Vec::with_capacity(cols.len());
        for (i, c) in cols.iter().enumerate() {
            let p = r.pos;
            let (s, q, more) = r.field(&c.name)?;
            if more != (i + 1 < cols.len()) {
                return Err(p.err("COLUMN_COUNT", &c.name, "wrong number of fields"));
            }
            raw.push((p, s, q));
        }

        for (i, (p, s, q)) in raw.into_iter().enumerate() {
            let c = &mut cols[i];
            if i == key && s.is_empty() {
                return Err(p.err("INVALID_KEY", &c.name, "empty primary key"));
            }
            c.push(s, q)
                .map_err(|code| p.err(code, &c.name, &format!("expected {}", c.ty)))?;
            if i == key && !keys.insert(c.json(rows).to_string()) {
                return Err(p.err("DUPLICATE_KEY", &c.name, "duplicate primary key"));
            }
        }
        rows += 1;
    }
    let rules = r.rules("@formula", &mut names)?;
    let sums = r.rules("@summary", &mut names)?;
    if !r.rest.is_empty() {
        return Err(r.pos.err(
            "INVALID_SECTION",
            "",
            "unknown, duplicate or misplaced section",
        ));
    }
    let plan = formula::compile(&cols, &rules, &sums)?;
    Ok(Book {
        name,
        cols,
        key,
        rows,
        rules,
        sums,
        plan,
    })
}
impl Book {
    pub fn encode(&self) -> String {
        self.encode_trial(&dependency::Trial::default())
    }
    pub(crate) fn encode_trial(&self, t: &dependency::Trial) -> String {
        let mut out = format!(
            "@version 0.2\n@calculation decimal-v1\n@sheet {}\n@mode table\n@schema\n",
            self.name
        );
        for (i, c) in self.cols.iter().enumerate() {
            out.push_str(&format!(
                "{}:{}{}\n",
                c.name,
                c.ty,
                if i == self.key { ":primary" } else { "" }
            ))
        }
        out.push_str("@data\n");
        for row in 0..self.rows {
            for (i, v) in self.cols.iter().enumerate() {
                if i > 0 {
                    out.push(',')
                }
                match t
                    .inputs
                    .get(&row)
                    .and_then(|changes| changes.get(&i))
                    .map_or_else(|| v.json(row), |(v, _)| v.clone())
                {
                    Value::Null => (),
                    Value::String(s)
                        if s.is_empty()
                            || s.contains(['"', ',', '\n'])
                            || (i == 0 && s.starts_with('@')) =>
                    {
                        out.push_str(&format!("\"{}\"", s.replace('"', "\"\"")))
                    }
                    Value::String(s) => out.push_str(&s),
                    x => out.push_str(&x.to_string()),
                }
            }
            out.push('\n')
        }
        for (header, rules) in [("@formula\n", &self.rules), ("@summary\n", &self.sums)] {
            if !rules.is_empty() {
                out.push_str(header)
            }
            for rule in rules {
                out.push_str(&format!("{} = {}\n", rule.name, rule.expr))
            }
        }
        out
    }
}

#[path = "csv.rs"]
mod csv;
pub use csv::import_csv;
