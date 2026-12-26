use super::*;
use formula::Token;
use std::collections::{BTreeMap, BTreeSet};

/// Node IDs use declaration order: inputs, calculated columns, summaries.
pub(crate) struct Graph {
    pub parents: Vec<Vec<usize>>,
    children: Vec<Vec<usize>>,
}
impl Graph {
    pub fn new(b: &Book) -> Self {
        let mut parents = vec![vec![]; b.cols.len()];
        for program in &b.plan.programs {
            let mut fields = vec![];
            for token in program {
                if let Token::Field(i) = token
                    && !fields.contains(i)
                {
                    fields.push(*i)
                }
            }
            parents.push(fields);
        }
        parents.extend(b.plan.sums.iter().map(|&i| vec![i]));
        let mut children = vec![vec![]; parents.len()];
        for (node, refs) in parents.iter().enumerate() {
            for &source in refs {
                children[source].push(node)
            }
        }
        Self { parents, children }
    }
    fn downstream(&self, inputs: impl Iterator<Item = usize>) -> BTreeSet<usize> {
        let mut stack: Vec<_> = inputs.collect();
        let mut dirty = BTreeSet::new();
        while let Some(i) = stack.pop() {
            for &child in &self.children[i] {
                if dirty.insert(child) {
                    stack.push(child)
                }
            }
        }
        dirty
    }
}

#[derive(Default)]
pub(crate) struct Trial {
    pub inputs: BTreeMap<usize, BTreeMap<usize, (Value, Option<Num>)>>,
    pub computed: BTreeMap<(usize, usize), Num>,
    pub totals: BTreeMap<usize, Num>,
}
pub(crate) struct Cache {
    pub columns: Vec<Vec<Num>>,
    pub totals: Vec<Num>,
    exact: Vec<Option<ExactSum>>,
}
// For N nonmissing numbers at one scale, N * max(abs(units)) < 10^34
// makes every ordered partial sum exact, including across sign changes.
#[derive(Clone, Copy)]
struct ExactSum {
    places: u8,
    limit: i128,
}
impl ExactSum {
    fn units(self, n: Num) -> Option<i128> {
        n.fixed_units(self.places)
            .filter(|v| v.unsigned_abs() <= self.limit as u128)
    }
}
fn engine() -> Engine {
    Engine {
        auto: true,
        ..Default::default()
    }
}
impl Book {
    pub(crate) fn end(&self) -> usize {
        self.cols.len() + self.rules.len()
    }
    pub(crate) fn field(&self, i: usize) -> &str {
        if i < self.cols.len() {
            &self.cols[i].name
        } else if i < self.end() {
            &self.rules[i - self.cols.len()].name
        } else {
            &self.sums[i - self.end()].name
        }
    }
    fn inputs(&self, row: usize) -> Vec<Option<Num>> {
        let mut v: Vec<_> = self.cols.iter().map(|c| c.number(row)).collect();
        v.resize(self.end(), None);
        v
    }
    fn failure(&self, row: usize, node: usize, cause: &str, at: Option<usize>) -> Value {
        let mut path = vec![self.field(node)];
        if let Some(i) = at {
            let tokens = &self.plan.programs[node - self.cols.len()];
            // For division, the last complete postfix operand is the denominator.
            let mut required = 1;
            let end = if cause == "DIV_BY_ZERO" { i } else { i + 1 };
            for token in tokens[..end].iter().rev() {
                match token {
                    Token::Field(f) => {
                        path.push(self.field(*f));
                        required -= 1;
                    }
                    Token::Literal(_) => required -= 1,
                    Token::Neg | Token::Pos | Token::Round(_) => (),
                    Token::Op(_) => required += 1,
                    _ => break,
                }
                if required == 0 {
                    break;
                }
            }
        } else {
            path.push(self.field(self.plan.sums[node - self.end()]))
        }
        json!({"code":"CALCULATION_ERROR","cause":cause,"sheet":self.name,"key":self.cols[self.key].json(row),"field":self.field(node),"path":path,"calculation":"decimal-v1"})
    }
    pub(crate) fn cache(&self) -> Result<Cache> {
        self.check_budget()?;
        let mut e = engine();
        let mut columns: Vec<Vec<Num>> = (0..self.rules.len())
            .map(|_| Vec::with_capacity(self.rows))
            .collect();
        let mut totals = vec![formula::Aggregate::default(); self.sums.len()];
        let mut first = BTreeMap::new();
        let leaders: Vec<_> = self
            .plan
            .sums
            .iter()
            .enumerate()
            .map(|(j, &target)| {
                *first
                    .entry((target, self.plan.aggregates[j].as_str()))
                    .or_insert(j)
            })
            .collect();
        let mut exact = vec![None; self.sums.len()];
        let limit = (10i128.pow(34) - 1) / self.rows.max(1) as i128;
        for row in 0..self.rows {
            let mut values = self.inputs(row);
            for &i in &self.plan.order {
                let field = self.cols.len() + i;
                let n = formula::eval(&mut e, &self.plan.programs[i], &values)
                    .map_err(|(cause, i)| self.failure(row, field, cause, Some(i)))?;
                values[field] = Some(n);
                columns[i].push(n);
            }
            for (j, &target) in self.plan.sums.iter().enumerate() {
                if leaders[j] != j {
                    continue;
                }
                if row == 0 && self.plan.aggregates[j] == "SUM" && self.plan.types[target].is_some()
                {
                    exact[j] = values[target].map(|n| ExactSum {
                        places: n.places,
                        limit,
                    });
                }
                if let Some(bound) = exact[j]
                    && values[target].and_then(|n| bound.units(n)).is_none()
                {
                    exact[j] = None;
                }
                if self.plan.types[target].is_some()
                    && let Some(x) = values[target]
                {
                    totals[j]
                        .add(&self.plan.aggregates[j], x, &mut e)
                        .map_err(|cause| self.failure(row, self.end() + j, cause, None))?
                }
            }
        }
        let totals=leaders.iter().enumerate().map(|(j,&leader)|totals[leader].finish(&self.plan.aggregates[j],&mut e).map_err(|cause|json!({"code":"CALCULATION_ERROR","cause":cause,"field":self.sums[j].name}))).collect::<Result<Vec<_>>>()?;
        Ok(Cache {
            columns,
            totals,
            exact,
        })
    }
}
impl Session {
    fn exact_sum(&self, j: usize, target: usize, t: &Trial) -> Option<Num> {
        let bound = self.cache.exact[j]?;
        let mut units = self.cache.totals[j].fixed_units(bound.places)?;
        for (&row, inputs) in &t.inputs {
            let old = if target < self.book.cols.len() {
                if !inputs.contains_key(&target) {
                    continue;
                }
                self.book.cols[target].number(row)?
            } else {
                if !t.computed.contains_key(&(row, target)) {
                    continue;
                }
                self.cache.columns[target - self.book.cols.len()][row]
            };
            let new = self.number(row, target, t)?;
            units += bound.units(new)? - bound.units(old)?;
        }
        Some(Num::input(units, bound.places))
    }
    pub(crate) fn recalc(&self, t: &mut Trial) -> Result<()> {
        let b = &self.book;
        let mut e = engine();
        let mut sums = BTreeSet::new();
        for (&row, inputs) in &t.inputs {
            let dirty = self.graph.downstream(inputs.keys().copied());
            let mut values = b.inputs(row);
            for (&f, (_, n)) in inputs {
                values[f] = *n
            }
            for &i in &b.plan.order {
                let f = b.cols.len() + i;
                let value = if dirty.contains(&f) {
                    let n = formula::eval(&mut e, &b.plan.programs[i], &values)
                        .map_err(|(cause, i)| b.failure(row, f, cause, Some(i)))?;
                    t.computed.insert((row, f), n);
                    n
                } else {
                    self.cache.columns[i][row]
                };
                values[f] = Some(value);
            }
            sums.extend(dirty.range(b.end()..).copied());
        }
        // Preserve logical summary counts even when identical folds share a result.
        let mut shared = BTreeMap::new();
        for node in sums {
            let target = b.plan.sums[node - b.end()];
            let mut agg = formula::Aggregate::default();
            let op = &b.plan.aggregates[node - b.end()];
            let key = (target, op.as_str());
            if let Some(&value) = shared.get(&key) {
                t.totals.insert(node, value);
                continue;
            }
            if let Some(value) = self.exact_sum(node - b.end(), target, t) {
                shared.insert(key, value);
                t.totals.insert(node, value);
                continue;
            }
            for row in 0..b.rows {
                if b.plan.types[target].is_some()
                    && let Some(n) = self.number(row, target, t)
                {
                    agg.add(op, n, &mut e)
                        .map_err(|cause| b.failure(row, node, cause, None))?
                }
            }
            t.totals.insert(
                node,
                agg.finish(op, &mut e).map_err(
                    |cause| json!({"code":"CALCULATION_ERROR","cause":cause,"field":b.field(node)}),
                )?,
            );
            shared.insert(key, t.totals[&node]);
        }
        Ok(())
    }
}
