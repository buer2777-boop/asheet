use super::*;
pub(super) enum Token {
    Literal(Num),
    Field(usize),
    Neg,
    Pos,
    Compare(String),
    Logic(bool, usize),
    Round(i32),
    Branch(usize),
    Jump(usize),
    Merge(u8),
    Op(char),
}
pub(super) struct Plan {
    pub(super) programs: Vec<Vec<Token>>,
    pub(super) order: Vec<usize>,
    pub(super) aggregates: Vec<String>,
    pub(super) types: Vec<Option<u8>>,
    pub(super) sums: Vec<usize>,
}
struct Parser<'a> {
    rule: &'a Rule,
    rest: &'a str,
    cols: &'a [Column],
    rules: &'a [Rule],
    program: Vec<Token>,
}
impl Parser<'_> {
    fn err(&self, code: &str, reason: &str) -> Value {
        let mut p = self.rule.pos;
        p.col += self.rule.expr[..self.rule.expr.len() - self.rest.len()]
            .chars()
            .count();
        p.err(code, &self.rule.name, reason)
    }
    fn peek(&mut self) -> Option<char> {
        self.rest = self.rest.trim_start();
        self.rest.chars().next()
    }
    fn take(&mut self, c: char) -> bool {
        if self.peek() == Some(c) {
            self.rest = &self.rest[c.len_utf8()..];
            true
        } else {
            false
        }
    }
    fn name(&mut self) -> &str {
        let n = self
            .rest
            .find(|c: char| !c.is_alphanumeric() && c != '_')
            .unwrap_or(self.rest.len());
        let (s, tail) = self.rest.split_at(n);
        self.rest = tail;
        s
    }
    fn bind(&self, name: &str, aggregate: bool) -> Result<usize> {
        if let Some(i) = self.cols.iter().position(|c| c.name == name) {
            if !aggregate && !self.cols[i].numeric() && self.cols[i].ty != "boolean" {
                return Err(self.err("TYPE_ERROR", "arithmetic requires numeric fields"));
            }
            return Ok(i);
        }
        self.rules
            .iter()
            .position(|r| r.name == name)
            .map(|i| i + self.cols.len())
            .ok_or_else(|| self.err("INVALID_REFERENCE", &format!("unknown field {name}")))
    }
    fn need(&mut self, c: char) -> Result<()> {
        if self.take(c) {
            Ok(())
        } else {
            Err(self.err("INVALID_FORMULA", &format!("expected {c}")))
        }
    }
    fn function(&mut self, name: &str, depth: u8) -> Result<()> {
        match name {
            "IF" => {
                self.expression(0, depth)?;
                self.need(',')?;
                let branch = self.program.len();
                self.program.push(Token::Branch(0));
                self.expression(0, depth)?;
                self.need(',')?;
                let jump = self.program.len();
                self.program.push(Token::Jump(0));
                self.program[branch] = Token::Branch(jump + 1);
                self.expression(0, depth)?;
                self.program[jump] = Token::Jump(self.program.len());
                self.program.push(Token::Merge(0));
            }
            "ROUND" => {
                self.expression(0, depth)?;
                self.need(',')?;
                self.peek();
                let raw = self.rest.split(')').next().unwrap().trim();
                let n = raw
                    .parse::<i32>()
                    .ok()
                    .filter(|n| (-34..=34).contains(n))
                    .ok_or_else(|| {
                        self.err("INVALID_ROUND_DIGITS", "expected integer from -34 to 34")
                    })?;
                self.rest = &self.rest[raw.len()..];
                self.program.push(Token::Round(n))
            }
            "AND" | "OR" => {
                let mut count = 0;
                loop {
                    self.expression(0, depth)?;
                    count += 1;
                    if !self.take(',') {
                        break;
                    }
                }
                self.program.push(Token::Logic(name == "AND", count));
            }
            _ => return Err(self.err("UNKNOWN_FUNCTION", "unsupported row function")),
        }
        self.need(')')
    }
    // Precedence climbing emits a flat stack program, shared by every row.
    fn expression(&mut self, min: u8, depth: u8) -> Result<()> {
        if depth > 64 {
            return Err(self.err("LIMIT_EXCEEDED", "expression nesting exceeds 64"));
        }
        if self.take('(') {
            self.expression(0, depth + 1)?;
            if !self.take(')') {
                return Err(self.err("INVALID_FORMULA", "expected )"));
            }
        } else if self.take('-') {
            self.expression(3, depth + 1)?;
            self.program.push(Token::Neg)
        } else if self.take('+') {
            self.expression(3, depth + 1)?;
            self.program.push(Token::Pos)
        } else if self.peek().is_some_and(|c| c.is_ascii_digit()) {
            let n = self
                .rest
                .find(|c: char| !c.is_ascii_digit() && c != '.')
                .unwrap_or(self.rest.len());
            let v = Num::literal(&self.rest[..n])
                .map_err(|code| self.err(code, "invalid decimal literal"))?;
            self.rest = &self.rest[n..];
            self.program.push(Token::Literal(v));
        } else {
            let before = self.rest;
            let name = self.name().to_owned();
            if name.is_empty() {
                return Err(self.err("INVALID_FORMULA", "expected operand"));
            }
            if self.take('(') {
                self.function(&name, depth + 1)?
            } else {
                let tail = self.rest;
                self.rest = before;
                let f = self.bind(&name, false)?;
                self.rest = tail;
                self.program.push(Token::Field(f));
            }
        }
        while let Some(c) = self.peek() {
            let prec = match c {
                '=' | '<' | '>' => 0,
                '+' | '-' => 1,
                '*' | '/' => 2,
                _ => break,
            };
            if prec < min {
                break;
            }
            let op = if prec == 0 {
                let len = if ["<=", ">=", "<>"]
                    .iter()
                    .any(|op| self.rest.starts_with(op))
                {
                    2
                } else {
                    1
                };
                let cmp = self.rest[..len].to_owned();
                self.rest = &self.rest[len..];
                Token::Compare(cmp)
            } else {
                self.take(c);
                Token::Op(c)
            };
            self.expression(prec + 1, depth + 1)?;
            self.program.push(op)
        }
        Ok(())
    }
}
pub(super) fn compile(cols: &[Column], rules: &[Rule], sums: &[Rule]) -> Result<Plan> {
    let mut programs = vec![];
    let mut targets = vec![];
    let mut aggregates = vec![];
    for (i, rule) in rules.iter().chain(sums).enumerate() {
        let mut p = Parser {
            rule,
            rest: &rule.expr,
            cols,
            rules,
            program: vec![],
        };
        if rule.expr.len() > 8192 {
            return Err(p.err("LIMIT_EXCEEDED", "expression exceeds 8192 bytes"));
        }
        if i < rules.len() {
            p.expression(0, 0)?;
            programs.push(std::mem::take(&mut p.program))
        } else {
            let agg = p.name().to_owned();
            if !matches!(agg.as_str(), "SUM" | "COUNT" | "AVERAGE" | "MIN" | "MAX") {
                return Err(p.err("UNKNOWN_FUNCTION", "unknown aggregate"));
            }
            if !p.take('(') {
                return Err(p.err("INVALID_FORMULA", "expected ("));
            }
            p.peek();
            let field = p.name().to_owned();
            aggregates.push(agg);
            targets.push(p.bind(&field, true)?);
            if !p.take(')') {
                return Err(p.err("INVALID_FORMULA", "expected )"));
            }
        }
        if p.peek().is_some() {
            return Err(p.err("INVALID_FORMULA", "unexpected token"));
        }
    }
    // Follow unresolved dependencies iteratively to avoid recursion on long chains.
    let mut done = vec![false; rules.len()];
    let mut order = vec![];
    for root in 0..rules.len() {
        if done[root] {
            continue;
        }
        let mut path = vec![root];
        while let Some(&i) = path.last() {
            let next = programs[i].iter().find_map(|t| match t {
                Token::Field(j) if *j >= cols.len() && !done[*j - cols.len()] => {
                    Some(*j - cols.len())
                }
                _ => None,
            });
            if let Some(j) = next {
                if let Some(k) = path.iter().position(|&v| v == j) {
                    path.push(j);
                    let cycle = path[k..]
                        .iter()
                        .map(|&v| rules[v].name.as_str())
                        .collect::<Vec<_>>()
                        .join(" -> ");
                    return Err(rules[i].pos.err("CYCLE", &rules[i].name, &cycle));
                }
                path.push(j)
            } else {
                done[i] = true;
                order.push(i);
                path.pop();
            }
        }
    }
    // Some(scale) is numeric, None is boolean. Check even skipped branches.
    let mut types: Vec<_> = cols
        .iter()
        .map(|c| match c.data {
            Data::Decimal(_, k, _) => Some(k),
            Data::Int(_) => Some(0),
            _ => None,
        })
        .collect();
    types.resize(cols.len() + rules.len(), None);
    for &i in &order {
        let r = &rules[i];
        types[cols.len() + i] = infer(&mut programs[i], &types).ok_or_else(|| {
            r.pos
                .err("TYPE_ERROR", &r.name, "incompatible operands or branches")
        })?;
    }
    Ok(Plan {
        aggregates,
        types,
        programs,
        order,
        sums: targets,
    })
}
fn infer(tokens: &mut [Token], types: &[Option<u8>]) -> Option<Option<u8>> {
    let mut stack: Vec<Option<u8>> = vec![];
    for token in tokens {
        let ty = match token {
            Token::Literal(x) => Some(x.places),
            Token::Field(f) => types[*f],
            Token::Pos | Token::Neg => Some(stack.pop()??),
            Token::Round(n) => {
                stack.pop()??;
                Some((*n).max(0) as u8)
            }
            Token::Op(op) => {
                let b = stack.pop()??;
                let a: u8 = stack.pop()??;
                Some(match op {
                    '*' => (a + b).min(34),
                    '/' => 0,
                    _ => a.max(b),
                })
            }
            Token::Compare(_) => {
                stack.pop()??;
                stack.pop()??;
                None
            }
            Token::Logic(_, n) => {
                for _ in 0..*n {
                    if stack.pop()?.is_some() {
                        return None;
                    }
                }
                None
            }
            Token::Branch(_) => {
                if stack.pop()?.is_some() {
                    return None;
                }
                continue;
            }
            Token::Jump(_) => continue,
            Token::Merge(scale) => match (stack.pop()?, stack.pop()?) {
                (Some(b), Some(a)) => {
                    *scale = a.max(b);
                    Some(*scale)
                }
                (None, None) => None,
                _ => return None,
            },
        };
        stack.push(ty)
    }
    stack.pop()
}
fn flag(b: bool) -> Num {
    Num::input(i128::from(b), 0)
}
fn truth(x: Num) -> bool {
    !x.compare(Num::zero()).is_eq()
}
pub(super) fn eval(
    engine: &mut Engine,
    tokens: &[Token],
    values: &[Option<Num>],
) -> std::result::Result<Num, (&'static str, usize)> {
    let mut stack = vec![];
    let mut at = 0;
    while at < tokens.len() {
        match &tokens[at] {
            Token::Literal(n) => stack.push(*n),
            Token::Field(i) => stack.push(values[*i].ok_or(("MISSING", at))?),
            Token::Neg => {
                let n = stack.pop().unwrap();
                stack.push(n.negate())
            }
            Token::Pos => (),
            Token::Round(d) => {
                let x = stack.pop().unwrap();
                stack.push(x.round(*d).map_err(|c| (c, at))?)
            }
            Token::Branch(dest) => {
                if !truth(stack.pop().unwrap()) {
                    at = *dest;
                    continue;
                }
            }
            Token::Jump(dest) => {
                at = *dest;
                continue;
            }
            Token::Merge(k) => stack.last_mut().unwrap().places = *k,
            Token::Logic(and, count) => {
                let mut v = *and;
                for _ in 0..*count {
                    let x = truth(stack.pop().unwrap());
                    v = if *and { v && x } else { v || x }
                }
                stack.push(flag(v))
            }
            Token::Compare(op) => {
                let b = stack.pop().unwrap();
                let cmp = stack.pop().unwrap().compare(b);
                stack.push(flag(match op.as_str() {
                    "=" => cmp.is_eq(),
                    "<>" => cmp.is_ne(),
                    "<" => cmp.is_lt(),
                    ">" => cmp.is_gt(),
                    "<=" => cmp.is_le(),
                    _ => cmp.is_ge(),
                }))
            }
            Token::Op(op) => {
                let b = stack.pop().unwrap();
                let a = stack.pop().unwrap();
                stack.push(engine.binary(*op, a, b).map_err(|c| (c, at))?)
            }
        }
        at += 1;
    }
    Ok(stack.pop().unwrap())
}
#[derive(Default, Clone)]
pub(super) struct Aggregate {
    count: i128,
    value: Option<Num>,
}
impl Aggregate {
    pub fn add(&mut self, op: &str, v: Num, e: &mut Engine) -> numeric::Res<()> {
        self.count += 1;
        let prev = self.value.unwrap_or_else(Num::zero);
        self.value = Some(match op {
            "COUNT" => return Ok(()),
            "MIN" if self.count > 1 && prev.compare(v).is_le() => prev,
            "MAX" if self.count > 1 && prev.compare(v).is_ge() => prev,
            "MIN" | "MAX" => v,
            _ => e.binary('+', prev, v)?,
        });
        Ok(())
    }
    pub fn finish(&self, op: &str, e: &mut Engine) -> numeric::Res<Num> {
        match op {
            "COUNT" => Ok(Num::input(self.count, 0)),
            "SUM" => Ok(self.value.unwrap_or_else(Num::zero)),
            "AVERAGE" => e.binary('/', self.value.ok_or("NO_DATA")?, Num::input(self.count, 0)),
            _ => self.value.ok_or("NO_DATA"),
        }
    }
}
impl Book {
    pub(super) fn display(&self, i: usize, x: Num) -> Value {
        if i < self.end() && self.plan.types[i].is_none() {
            json!(truth(x))
        } else {
            Value::String(x.render())
        }
    }
}
impl Book {
    pub fn calculate(&self) -> Result<Value> {
        self.calculate_with(&mut Engine {
            auto: true,
            ..Default::default()
        })
    }
    #[doc(hidden)]
    pub fn calculate_with(&self, engine: &mut Engine) -> Result<Value> {
        let mut rows = vec![];
        let mut totals = vec![Aggregate::default(); self.sums.len()];
        self.check_budget()?;
        let mut bytes = 0;
        for idx in 0..self.rows {
            let failure = |r: &Rule, code: &str| {
                let mut e = Pos {
                    record: idx + 1,
                    ..r.pos
                }
                .err(code, &r.name, &r.expr);
                e["key"] = self.cols[self.key].json(idx);
                e["sheet"] = json!(self.name);
                e["calculation"] = json!("decimal-v1");
                e
            };
            let mut fields = json!({});
            let mut values = Vec::with_capacity(self.cols.len() + self.rules.len());
            for col in &self.cols {
                values.push(col.number(idx));
                fields[&col.name] = col.json(idx);
            }
            values.resize(self.cols.len() + self.rules.len(), None);
            for &i in &self.plan.order {
                let rule = &self.rules[i];
                let n = eval(engine, &self.plan.programs[i], &values)
                    .map_err(|(code, _)| failure(rule, code))?;
                fields[&rule.name] = self.display(self.cols.len() + i, n);
                values[self.cols.len() + i] = Some(n);
            }
            for (j, &target) in self.plan.sums.iter().enumerate() {
                if self.plan.types[target].is_some()
                    && let Some(v) = &values[target]
                {
                    totals[j]
                        .add(&self.plan.aggregates[j], *v, engine)
                        .map_err(|code| failure(&self.sums[j], code))?
                }
            }
            bytes += fields.to_string().len() + 1;
            if bytes > 64 * 1024 * 1024 {
                return Err(json!({"code":"LIMIT_EXCEEDED","reason":"row output exceeds 64 MiB"}));
            }
            rows.push(fields)
        }
        let mut result = json!({"sheet":self.name,"summary":{}});
        result["rows"] = Value::Array(rows);
        for (j, (r, agg)) in self.sums.iter().zip(totals).enumerate() {
            let n = agg
                .finish(&self.plan.aggregates[j], engine)
                .map_err(|code| r.pos.err(code, &r.name, &r.expr))?;
            result["summary"][&r.name] = Value::String(n.render())
        }
        Ok(result)
    }
}

impl Book {
    pub(crate) fn check_budget(&self) -> Result<()> {
        let steps = self.plan.programs.iter().map(Vec::len).sum::<usize>() + self.sums.len();
        if steps.saturating_mul(self.rows) > 10_000_000
            || self.rows * (self.cols.len() + self.rules.len()) > 2_000_000
        {
            return Err(json!({"code":"LIMIT_EXCEEDED","reason":"calculation budget exceeded"}));
        }
        Ok(())
    }
}
