use asheet::{Access, Session, parse};
use serde_json::{Value, json};
use std::{fmt::Write, hint::black_box, time::Instant};

fn main() {
    let seed: usize = std::env::args().nth(1).unwrap().parse().unwrap();
    let mut cases = vec![];
    for n in [100, 1000, 10000, 100000] {
        for sums in [0, 1, 20] {
            cases.push((n, sums));
        }
    }
    let mut state = seed + 261226;
    for i in (1..cases.len()).rev() {
        state = state.wrapping_mul(1664525).wrapping_add(1013904223);
        cases.swap(i, state % (i + 1));
    }
    for (n, sums) in cases {
        let mut source = include_str!("../../examples/sales.asheet")
            .split_once("@data")
            .unwrap()
            .0
            .to_string();
        source.push_str("@data\n");
        for i in 0..n {
            writeln!(source, "{i:07},X,200,30.00").unwrap();
        }
        source.push_str("@formula\nrevenue = quantity * price\n");
        if sums > 0 {
            source.push_str("@summary\n");
        }
        for j in 0..sums {
            writeln!(source, "total{j} = SUM(revenue)").unwrap();
        }
        let start = Instant::now();
        let book = parse(source.as_bytes()).unwrap();
        let parse_us = start.elapsed().as_micros();
        let start = Instant::now();
        let session = Session::new(book, Access::FULL).unwrap();
        let init_us = start.elapsed().as_micros();
        let mut ops = vec!["middle"];
        if sums == 1 {
            ops.extend([
                "first",
                "last",
                "batch",
                "unrelated",
                "read",
                "find",
                "explain",
            ]);
        }
        let len = ops.len();
        ops.rotate_left(seed % len);
        for op in ops {
            let idx = match op {
                "first" | "batch" => 0,
                "last" => n - 1,
                _ => n / 2,
            };
            let key = format!("{idx:07}");
            let count = if op == "batch" { 100 } else { 1 };
            let changes:Vec<_>=(idx..idx+count).map(|i|{
 if op=="unrelated"{json!({"key":key,"field":"product","expect":"X","set":"Y"})}
 else {json!({"key":format!("{i:07}"),"field":"quantity","expect":"200","set":"180"})}
 }).collect();
            let q = match op {
                "read" => json!({"op":op,"key":key,"fields":["revenue"]}),
                "find" => json!({"op":op,"filter":{"product":"X"},"limit":1}),
                "explain" => json!({"op":op,"field":"revenue","key":key}),
                _ => {
                    json!({"op":"preview","changes":changes,"baseRevision":session.revision(),"limit":1000})
                }
            };
            let mut times = vec![];
            for i in 0..35 {
                let t = Instant::now();
                let v = black_box(session.request(&q).unwrap());
                let ns = t.elapsed().as_nanos() as u64;
                match op {
                    "read" => assert_eq!(v["rows"][0], json!({"id":key,"revenue":"6000.00"})),
                    "find" => assert_eq!(v["total"], n),
                    "explain" => assert_eq!(v["explanation"]["value"], "6000.00"),
                    "unrelated" => {
                        assert_eq!(v["counts"]["recomputedCells"], 0);
                        assert_eq!(v["counts"]["recomputedSummaries"], 0);
                        assert_eq!(v["direct"][0]["after"], "Y");
                    }
                    _ => {
                        assert_eq!(v["counts"]["recomputedCells"], count);
                        assert_eq!(v["counts"]["recomputedSummaries"], sums);
                        for (j, c) in changes.iter().enumerate() {
                            assert_eq!(v["derived"][j]["key"], c["key"]);
                            assert_eq!(v["derived"][j]["after"], "5400.00");
                        }
                        for j in 0..sums {
                            assert_eq!(
                                v["derived"][count + j]["after"],
                                format!("{}.00", 6000 * n - count * 600)
                            );
                        }
                    }
                }
                if i >= 5 {
                    times.push(ns);
                }
            }
            println!(
                "{}",
                json!({"n":n,"sums":sums,"op":op,"ns":times,"process":seed,"parse_us":parse_us,"init_us":init_us})
            );
        }
        let d: Value = session.request(&json!({"op":"describe"})).unwrap();
        for j in 0..sums {
            assert_eq!(
                d["summaries"][format!("total{j}")],
                format!("{}.00", 6000 * n)
            );
        }
    }
}
