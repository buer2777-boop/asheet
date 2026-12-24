use asheet::numeric::{Engine, Num};
use std::{hint::black_box, time::Instant};
fn main() {
    let args = std::env::args().collect::<Vec<_>>();
    let n = args[1].parse::<usize>().unwrap();
    let auto = args[2] == "auto";
    let kind = args[3].as_str();
    let (a, b, op, ty) = match kind {
        "sales" => ("200", "30.00", '*', "decimal(18,2)"),
        "count" => ("1", "2", '+', "integer"),
        "wide" => (
            "9999999999999999999999999999999999",
            "9999999999999999999999999999999999",
            '*',
            "decimal(34,0)",
        ),
        "gap" => (
            "1000000000000000000000000000000000",
            "0.0000000000000000000000000000000001",
            '+',
            "decimal(34,34)",
        ),
        _ => unreachable!(),
    };
    let left = if kind == "sales" || kind == "count" {
        "integer"
    } else {
        "decimal(34,0)"
    };
    let mut input = format!(
        "@version 0.2\n@calculation decimal-v1\n@sheet test\n@mode table\n@schema\nid:integer:primary\na:{left}\nb:{ty}\n@data\n"
    );
    for i in 0..n {
        input.push_str(&format!("{i},{a},{b}\n"))
    }
    input.push_str(&format!(
        "@formula\nx = a {op} b{}\n@summary\ntotal = SUM(x)\n",
        if kind == "wide" { " / b" } else { "" }
    ));
    let a = Num::literal(a).unwrap();
    let b = Num::literal(b).unwrap();
    for _ in 0..33 {
        let mut engine = Engine {
            auto,
            ..Default::default()
        };
        let t = Instant::now();
        let mut sum = Num::zero();
        for _ in 0..n {
            let mut v = engine.binary(op, black_box(a), black_box(b)).unwrap();
            if kind == "wide" {
                v = engine.binary('/', v, b).unwrap()
            }
            sum = engine.binary('+', sum, v).unwrap();
        }
        let pure = t.elapsed().as_micros();
        let t = Instant::now();
        let book = asheet::parse(input.as_bytes()).unwrap();
        let parse = t.elapsed().as_micros();
        let out = book.calculate_with(&mut engine).unwrap();
        assert_eq!(out["summary"]["total"], sum.render());
        black_box(out.to_string());
        let full = t.elapsed().as_micros();
        let s = engine.stats;
        println!(
            "{pure} {parse} {full} {} {} {} {} {}",
            s.integer, s.fixed, s.division, s.wide, s.alignment
        );
    }
}
