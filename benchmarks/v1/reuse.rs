use asheet::{Access, Session, parse};
use serde_json::json;
use std::{env, fs, time::Instant};
fn main() {
    let args: Vec<_> = env::args().collect();
    let keys: Vec<String> = serde_json::from_slice(&fs::read(&args[2]).unwrap()).unwrap();
    let t = Instant::now();
    let session = Session::new(parse(&fs::read(&args[1]).unwrap()).unwrap(), Access::FULL).unwrap();
    let init = t.elapsed().as_nanos() as u64;
    let mut times = vec![];
    let mut values = vec![];
    for key in keys {
        let t = Instant::now();
        let result = session
            .request(&json!({"op":"read","key":key,"fields":["revenue"]}))
            .unwrap();
        let v = result["rows"][0]["revenue"].as_str().unwrap().to_owned();
        times.push(t.elapsed().as_nanos() as u64);
        values.push(v);
    }
    println!("{}", json!({"ns":times,"init_ns":init,"values":values}));
}
