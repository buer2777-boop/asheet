// Test-only advancement of the trial cache. Production sessions remain immutable.
use super::*;
use dependency::Trial;
#[test]
fn incremental_vs_full_100_tables_100_steps() {
    let mut seed = 20261224u64;
    let mut pick = |n: usize| {
        seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1);
        (seed >> 32) as usize % n
    };
    for case in 0..100 {
        let mut data = String::from(
            "@version 0.2\n@calculation decimal-v1\n@sheet test\n@mode table\n@schema\nid:string:primary\nx:integer\ny:integer\n@data\n",
        );
        for row in 0..6 {
            data.push_str(&format!("{row},{},{}\n", pick(300), pick(300)))
        }
        data.push_str("@formula\n");
        let mut names = vec!["x".to_string(), "y".to_string()];
        for i in 0..8 {
            let a = &names[pick(names.len())];
            let b = &names[pick(names.len())];
            let op = ["+", "-", "*"][pick(3)];
            data.push_str(&format!("f{i} = ({a} {op} {b}) / {}\n", pick(9) + 1));
            names.push(format!("f{i}"));
        }
        data.push_str("@summary\nsx = SUM(x)\na = SUM(f3)\nb = SUM(f7)\n");
        let mut s = Session::new(parse(data.as_bytes()).unwrap(), Access::FULL).unwrap();
        for step in 0..100 {
            let mut t = Trial::default();
            for _ in 0..=pick(3) {
                let row = pick(6);
                let f = pick(2) + 1;
                let n = Num::input(pick(999) as i128 - 499, 0);
                t.inputs
                    .entry(row)
                    .or_default()
                    .insert(f, (json!(n.render()), Some(n)));
            }
            s.recalc(&mut t).unwrap();
            for (&row, changes) in &t.inputs {
                for (&f, (v, _)) in changes {
                    let Data::Int(col) = &mut s.book.cols[f].data else {
                        unreachable!()
                    };
                    col[row] = v.as_str().unwrap().parse().unwrap();
                }
            }
            for ((r, f), n) in t.computed {
                s.cache.columns[f - s.book.cols.len()][r] = n
            }
            for (node, n) in t.totals {
                s.cache.totals[node - s.book.end()] = n
            }
            let expected = s.book.calculate_with(&mut Engine::default()).unwrap();
            for (i, col) in s.cache.columns.iter().enumerate() {
                for (row, n) in col.iter().enumerate() {
                    assert_eq!(
                        expected["rows"][row][&s.book.rules[i].name],
                        n.render(),
                        "table {case}, step {step}, row {row}, column {i}"
                    )
                }
            }
            for (i, total) in s.cache.totals.iter().enumerate() {
                assert_eq!(
                    expected["summary"][&s.book.sums[i].name],
                    total.render(),
                    "table {case}, step {step}, sum {i}"
                )
            }
        }
    }
}
