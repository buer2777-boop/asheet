use asheet::{Access, Session, parse};
use serde_json::json;
use std::{fmt::Write, time::Instant};

fn session(rows: usize) -> Session {
    let sample = include_str!("../examples/sales.asheet");
    let (data, rules) = sample.split_once("@formula").unwrap();
    let mut input = data.to_owned();
    for id in 4..=rows {
        writeln!(input, "{id:06},产品 B,200,30.00").unwrap();
    }
    input.push_str("@formula");
    input.push_str(rules);
    Session::new(parse(input.as_bytes()).unwrap(), Access::FULL).unwrap()
}

fn main() {
    const WARMUP: usize = 3;
    const SAMPLES: usize = 30;
    println!("rows,changes,median_us,p95_us");
    for rows in [100, 10_000, 100_000] {
        let session = session(rows);
        let baseline = 20_000 + (rows - 3) * 6_000;
        for count in [1, 10] {
            let keys = std::iter::once("002".to_owned())
                .chain((4..=rows).map(|id| format!("{id:06}")))
                .take(count);
            let changes: Vec<_> = keys
                .map(|key| json!({"key":key,"field":"quantity","expect":"200","set":"180"}))
                .collect();
            let request = json!({
                "op": "preview", "baseRevision": session.revision(), "changes": changes
            });
            let expected = format!("{}.00", baseline - count * 600);
            let mut times = Vec::with_capacity(SAMPLES);
            for run in 0..WARMUP + SAMPLES {
                let start = Instant::now();
                let response = session.request(&request).unwrap();
                let elapsed = start.elapsed().as_secs_f64() * 1e6;
                assert_eq!(response["counts"]["recomputedCells"], count);
                assert_eq!(response["counts"]["recomputedSummaries"], 1);
                for (i, change) in changes.iter().enumerate() {
                    assert_eq!(response["derived"][i]["key"], change["key"]);
                    assert_eq!(response["derived"][i]["after"], "5400.00");
                }
                assert_eq!(response["derived"][count]["after"], expected);
                if run >= WARMUP {
                    times.push(elapsed);
                }
            }
            times.sort_by(f64::total_cmp);
            let median = (times[SAMPLES / 2 - 1] + times[SAMPLES / 2]) / 2.0;
            let p95 = times[(SAMPLES * 95).div_ceil(100) - 1];
            println!("{rows},{count},{median:.2},{p95:.2}");
        }
        let info = session.request(&json!({"op":"describe"})).unwrap();
        assert_eq!(info["summaries"]["total_revenue"], format!("{baseline}.00"));
    }
}
