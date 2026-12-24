use asheet::numeric::{Engine, Num};
use std::io::{BufRead, BufReader};
fn check(lines: impl BufRead) -> usize {
    let mut engines = [
        Engine::default(),
        Engine {
            auto: true,
            ..Default::default()
        },
    ];
    let mut count = 0;
    for line in lines.lines() {
        let line = line.unwrap();
        let v = line.split_whitespace().collect::<Vec<_>>();
        let a = Num::literal(v[0]).unwrap();
        let b = Num::literal(v[1]).unwrap();
        for engine in &mut engines {
            for (i, op) in ['+', '-', '*', '/'].into_iter().enumerate() {
                let result = engine
                    .binary(op, a, b)
                    .map(Num::render)
                    .unwrap_or_else(str::to_string);
                assert_eq!(
                    result,
                    v[2 + i],
                    "case {count} auto={} {} {op} {}",
                    engine.auto,
                    v[0],
                    v[1]
                );
            }
        }
        assert_eq!(a.compare(b) as i8, v[6].parse::<i8>().unwrap(), "{line}");
        assert_eq!(
            a.round(v[7].parse().unwrap())
                .map(Num::render)
                .unwrap_or_else(str::to_string),
            v[8],
            "{line}"
        );
        count += 1;
    }
    count
}
#[test]
fn frozen_oracle() {
    assert_eq!(check(include_bytes!("vectors/oracle.txt").as_slice()), 100)
}
#[test]
#[cfg_attr(debug_assertions, ignore = "100k Python oracle runs in release")]
fn independent_oracle() {
    use std::process::{Command, Stdio};
    let mut child = Command::new(if cfg!(windows) { "python" } else { "python3" })
        .args(["tests/oracle.py", "100000"])
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    assert_eq!(check(BufReader::new(child.stdout.take().unwrap())), 100000);
    assert!(child.wait().unwrap().success())
}
