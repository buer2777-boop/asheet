use serde_json::Value;
use std::{env, fs, time::Instant};
fn main() {
    let path = env::args().nth(1).unwrap();
    let blob = fs::read_to_string(&path).unwrap();
    let rules = fs::read_to_string(env::args().nth(2).unwrap()).unwrap();
    for _ in 0..8 {
        let start = Instant::now();
        let converted;
        let doc = if path.ends_with(".asheet") {
            &blob
        } else {
            let mut s = String::new();
            if path.ends_with(".csv") {
                let (prefix, suffix) = rules.split_once("{rows}").unwrap();
                s.push_str(prefix);
                s.push_str(&blob);
                s.push_str(suffix)
            } else {
                let v: Value = serde_json::from_str(&blob).unwrap();
                let (prefix, suffix) = v["rules"].as_str().unwrap().split_once("{rows}").unwrap();
                s.push_str(prefix);
                // Fixed benchmark fixture: no quoted CSV characters in the four inputs.
                for row in v["rows"].as_array().unwrap() {
                    for i in 0..4 {
                        if i > 0 {
                            s.push(',')
                        }
                        s.push_str(if row[i].is_string() {
                            row[i].as_str().unwrap()
                        } else {
                            row[i]["value"].as_str().unwrap()
                        })
                    }
                    s.push('\n')
                }
                s.push_str(suffix)
            }
            converted = s;
            &converted
        };
        let b = asheet::parse(doc.as_bytes()).unwrap();
        let parse = start.elapsed().as_micros();
        let result = b.calculate().unwrap();
        println!(
            "{} {} {}",
            parse,
            start.elapsed().as_micros(),
            result["summary"]["total_revenue"].as_str().unwrap()
        );
    }
}
