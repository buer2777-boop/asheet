//! B2-5 Rust path. All workbook operations go directly through the public M3 Store.
use asheet::{Access, Store};
use serde_json::{Value, json};
use std::{
    collections::HashMap,
    env,
    io::{self, Write},
    path::Path,
    time::Instant,
};

fn open() -> Store {
    let actor = env::var("USERNAME")
        .or_else(|_| env::var("USER"))
        .unwrap_or_else(|_| "local".into());
    Store::open(Path::new("books.sqlite3"), &actor, Access::FULL).unwrap()
}

fn cents(v: &Value) -> i64 {
    let (whole, frac) = v.as_str().unwrap().split_once('.').unwrap();
    assert_eq!(frac.len(), 2);
    format!("{whole}{frac}").parse().unwrap()
}

fn row(v: &Value) -> Value {
    json!([
        v["id"],
        v["d"].as_str().unwrap().parse::<i64>().unwrap(),
        cents(&v["revenue"])
    ])
}

struct Client {
    store: Store,
    rev: i64,
    cache: HashMap<String, Value>,
    requests: usize,
}

impl Client {
    fn call(&mut self, mut q: Value) -> Value {
        q["book"] = json!("orders");
        self.requests += 1;
        let r = self.store.request(&q).unwrap();
        assert_eq!(r["book"], "orders");
        assert_eq!(r["revision"], self.rev + i64::from(q["op"] == "commit"));
        r
    }
    fn read(&mut self, key: &str) -> Value {
        let r =
            self.call(json!({"op":"read","revision":self.rev,"key":key,"fields":["d","revenue"]}));
        let v = &r["rows"][0];
        self.cache.insert(key.to_owned(), v["d"].clone());
        row(v)
    }
    fn batch(&mut self, keys: impl Iterator<Item = String>) -> Value {
        Value::Array(keys.map(|k| self.read(&k)).collect())
    }
    fn find(&mut self) -> Value {
        let mut q = json!({"op":"find","revision":self.rev,"limit":100,"maxBytes":1048512,
            "fields":["revenue"],"filter":{"batch":"春季","region":"东","channel":"门店","refunded":false}});
        let mut out = vec![];
        let mut count = 0;
        loop {
            let page = self.call(q.clone());
            for r in page["rows"].as_array().unwrap() {
                count += 1;
                let amount = cents(&r["revenue"]);
                if amount >= 50000 {
                    out.push(json!([r["id"], amount]));
                }
            }
            if page["nextCursor"].is_null() {
                assert_eq!(page["total"], count);
                break;
            }
            q["cursor"] = page["nextCursor"].clone();
        }
        Value::Array(out)
    }
    fn trial(&mut self, changes: &[Value], commit: bool) -> i64 {
        let mut patch = vec![];
        for change in changes {
            let key = change[0].as_str().unwrap();
            if !self.cache.contains_key(key) {
                let v =
                    self.call(json!({"op":"read","key":key,"fields":["d"],"revision":self.rev}));
                self.cache.insert(key.to_owned(), v["rows"][0]["d"].clone());
            }
            patch.push(
                json!({"key":key,"field":"d","expect":self.cache[key],"set":change[1].to_string()}),
            );
        }
        let mut q = json!({"op":"preview","baseRevision":self.rev,"changes":patch,"limit":100,"maxBytes":1048512});
        let mut total = None;
        let mut token = Value::Null;
        let mut direct = 0;
        let mut derived = 0;
        loop {
            let page = self.call(q.clone());
            if token.is_null() {
                token = page["previewId"].clone();
            }
            assert_eq!(token, page["previewId"]);
            direct += page["direct"].as_array().unwrap().len();
            for v in page["derived"].as_array().unwrap() {
                derived += 1;
                if v["summary"] == "total" {
                    total = Some(cents(&v["after"]));
                }
            }
            if page["nextCursor"].is_null() {
                assert_eq!(direct, changes.len());
                assert_eq!(page["total"], direct + derived);
                break;
            }
            q["cursor"] = page["nextCursor"].clone();
        }
        if commit {
            let r=self.call(json!({"op":"commit","previewId":token,"requestId":format!("write-{}",self.rev),"baseRevision":self.rev}));
            assert_eq!(r["committed"], true);
            assert_eq!(r["previewId"], token);
            self.rev += 1;
            self.cache.clear();
        } else {
            assert_eq!(
                self.call(json!({"op":"cancel","previewId":token}))["cancelled"],
                true
            );
        }
        // The selected pool guarantees a strictly positive saving on each change.
        total.unwrap()
    }
    fn observe(&self, key: &str) -> Value {
        let v = open()
            .request(&json!({"op":"read","book":"orders","key":key,"fields":["d","revenue"]}))
            .unwrap();
        assert_eq!(v["revision"], self.rev);
        row(&v["rows"][0])
    }
}

fn ns(t: Instant) -> u64 {
    t.elapsed().as_nanos() as u64
}

fn main() {
    let job = env::args().nth(1).unwrap();
    let start = Instant::now();
    let mut db = Client {
        store: open(),
        rev: 1,
        cache: HashMap::new(),
        requests: 0,
    };
    db.call(json!({"op":"head"}));
    db.call(json!({"op":"describe","revision":1}));
    let first = db.read("00823147");
    println!("{}", json!([first, ns(start)]));
    io::stdout().flush().unwrap();
    let mut raw = String::new();
    io::stdin().read_line(&mut raw).unwrap();
    let plan: Value = serde_json::from_str(&raw).unwrap();
    let mut samples = vec![];
    let mut accepted = vec![];
    for item in plan["items"].as_array().unwrap() {
        let before = db.requests;
        let begin = Instant::now();
        let value = match job.as_str() {
            "read" | "probe" => db.read(item.as_str().unwrap()),
            "batch" => db.batch(
                item.as_array()
                    .unwrap()
                    .iter()
                    .map(|k| k.as_str().unwrap().to_owned()),
            ),
            "filter" => db.find(),
            "preview" => json!(db.trial(std::slice::from_ref(item), false)),
            "dynamic" => {
                accepted.push(item.clone());
                let amount = db.trial(&accepted, false);
                let take = amount >= plan["floor"].as_i64().unwrap();
                if !take {
                    accepted.pop();
                }
                json!([amount, take])
            }
            "commit" | "days" | "serial" => {
                let patch = item.as_array().unwrap();
                let prior = if job == "days" {
                    db.batch(patch.iter().map(|r| r[0].as_str().unwrap().to_owned()))
                } else {
                    json!([])
                };
                let amount = db.trial(patch, true);
                json!([amount, db.rev, prior])
            }
            _ => panic!("unexpected job"),
        };
        let elapsed = ns(begin);
        let mut entry = json!({"ns":elapsed,"value":value,"requests":db.requests-before});
        if matches!(job.as_str(), "days" | "serial" | "commit") {
            let key = item[0][0].as_str().unwrap();
            let t = Instant::now();
            let after = db.read(key);
            entry["cross_ns"] = json!(ns(t));
            let t = Instant::now();
            let same = db.read(key);
            entry["same_ns"] = json!(ns(t));
            assert_eq!(same, after);
            assert_eq!(db.observe(key), after);
            entry["after"] = after;
        }
        samples.push(entry);
    }
    println!("{}", json!({"samples":samples,"requests":db.requests}));
}
