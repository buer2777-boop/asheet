use asheet::{Access, Session, parse};
use serde_json::{Value, json};
use std::{
    io::Write,
    process::{Command, Stdio},
};
const SALES: &str = include_str!("../examples/sales.asheet");
fn open(s: &str) -> Session {
    Session::new(parse(s.as_bytes()).unwrap(), Access::FULL).unwrap()
}
fn change(key: &str, field: &str, a: &str, b: &str) -> Value {
    json!({"sheet":"sales","key":key,"field":field,"expect":{"number":a},"set":{"number":b}})
}
fn preview(s: &Session) -> Value {
    json!({"op":"preview","baseRevision":s.revision(),"changes":[change("002","quantity","200","180")]})
}
#[test]
fn sales_and_explain() {
    let s = open(SALES);
    let found=s.request(&json!({"op":"find","filter":{"product":"产品 B"},"fields":["quantity","price"],"limit":2})).unwrap();
    assert_eq!(
        found["rows"],
        json!([{"id":"002","quantity":"200","price":"30.00"}])
    );
    let mut q = preview(&s);
    let v = s.request(&q).unwrap();
    assert_eq!(
        v["counts"],
        json!({"direct":1,"derived":2,"affectedRows":1,"recomputedCells":1,"recomputedSummaries":1})
    );
    assert_eq!(v["derived"][0]["after"], "5400.00");
    assert_eq!(v["derived"][1]["after"], "19400.00");
    assert_eq!(v["derived"][1]["delta"], "-600.00");
    q["op"] = json!("explain");
    q["summary"] = json!("total_revenue");
    q["key"] = json!("002");
    q["depth"] = json!(2);
    let x = &s.request(&q).unwrap()["explanation"];
    assert_eq!(x["inputs"][0]["formula"], "quantity * price");
    assert_eq!(x["inputs"][0]["inputs"][0]["delta"], "-20");
    assert_eq!(x["inputs"][0]["inputs"][1]["value"], "30.00");
    assert_eq!(
        s.request(&json!({"op":"describe"})).unwrap()["summaries"]["total_revenue"],
        "20000.00"
    );
}
#[test]
fn batch_and_dependency() {
    let s = open(
        &SALES
            .replace(
                "\nrevenue =",
                "\nnext = revenue + 2\nother = price + 4\nrevenue =",
            )
            .replace("SUM(revenue)", "SUM(next)\nfixed = SUM(other)"),
    );
    let mut q = preview(&s);
    q["changes"]
        .as_array_mut()
        .unwrap()
        .push(change("001", "quantity", "100", "120"));
    let result = s.request(&q).unwrap();
    assert_eq!(result["counts"]["recomputedCells"], 4);
    assert_eq!(result["counts"]["recomputedSummaries"], 1);
    assert_eq!(result["derived"][4]["after"], "19806.00");
    q["changes"][1] = change("001", "quantity", "100", "130");
    assert_eq!(s.request(&q).unwrap()["counts"]["derived"], 4);
    q["changes"][1] = change("001", "quantity", "100", "120");
    q["limit"] = json!(1);
    for i in 0..7 {
        let v = s.request(&q).unwrap();
        assert_eq!(v["total"], 7);
        assert_eq!(v["truncated"], i < 6);
        q["cursor"] = v["nextCursor"].clone();
    }
}
#[test]
fn conflicts_and_failures() {
    let s = open(SALES);
    for (f, a, b, code) in [
        ("id", "2", "3", "READ_ONLY"),
        ("quantity", "199", "180", "EXPECT_MISMATCH"),
        ("revenue", "6000", "5400", "READ_ONLY"),
        ("total_revenue", "1", "2", "READ_ONLY"),
        ("price", "30", "30.123", "SCALE_EXCEEDED"),
        ("quantity", "200", "1.5", "INVALID_VALUE"),
    ] {
        let mut q = preview(&s);
        q["changes"][0] = change("002", f, a, b);
        assert_eq!(s.request(&q).unwrap_err()["code"], code);
    }
    let mut q = preview(&s);
    let duplicate = q["changes"][0].clone();
    q["changes"].as_array_mut().unwrap().push(duplicate);
    assert_eq!(s.request(&q).unwrap_err()["code"], "DUPLICATE_CHANGE");
    let newer = open(&SALES.replace("30.00", "31.00"));
    assert_eq!(
        newer.request(&preview(&s)).unwrap_err()["code"],
        "VERSION_CONFLICT"
    );
    let s = open(&SALES.replace("quantity * price", "price / quantity"));
    let mut q = preview(&s);
    q["changes"]
        .as_array_mut()
        .unwrap()
        .push(change("003", "quantity", "300", "0"));
    let e = s.request(&q).unwrap_err();
    assert_eq!(e["code"], "CALCULATION_ERROR");
    assert_eq!(e["cause"], "DIV_BY_ZERO");
    assert_eq!(e["path"], json!(["revenue", "quantity"]));
    assert_eq!(e["key"], "003");
    assert_eq!(
        s.request(&json!({"op":"read","key":"002","fields":["quantity"]}))
            .unwrap()["rows"][0]["quantity"],
        "200"
    );
}
#[test]
fn bounded_reads() {
    let s = open(&SALES.replace("产品 A", "产品 B"));
    let mut q = json!({"op":"find","filter":{"product":"产品 B"},"unique":true,"limit":1});
    let e = s.request(&q).unwrap_err();
    assert_eq!(e["code"], "AMBIGUOUS_MATCH");
    assert_eq!(e["total"], 2);
    q["unique"] = json!(false);
    let a = s.request(&q).unwrap();
    q["cursor"] = a["nextCursor"].clone();
    assert_eq!(s.request(&q).unwrap()["rows"], json!([{"id":"002"}]));
    assert_eq!(
        open(SALES).request(&q).unwrap_err()["code"],
        "INVALID_CURSOR"
    );
    q["fields"] = json!(["price"]);
    assert_eq!(s.request(&q).unwrap_err()["code"], "INVALID_CURSOR");
    let v = s
        .request(&json!({"op":"find","filter":{"price":"30.000"}}))
        .unwrap();
    assert_eq!(v["total"], 1);
    assert_eq!(
        s.request(&json!({"op":"read","key":"2"})).unwrap_err()["code"],
        "NOT_FOUND"
    );
    assert_eq!(
        s.request(&json!({"op":"find","maxBytes":32})).unwrap_err()["code"],
        "LIMIT_EXCEEDED"
    );
    let v = s
        .request(&json!({"op":"find","fields":["price","quantity","product"],"maxBytes":230}))
        .unwrap();
    assert!(v.to_string().len() <= 230);
    assert_eq!(v["truncated"], true);
}
#[test]
fn permissions() {
    let s = Session::new(
        parse(SALES.as_bytes()).unwrap(),
        Access {
            details: false,
            summaries: true,
            preview: false,
        },
    )
    .unwrap();
    for q in [
        json!({"op":"find"}),
        preview(&s),
        json!({"op":"explain","summary":"total_revenue","key":"002"}),
    ] {
        assert_eq!(s.request(&q).unwrap_err(), json!({"code":"FORBIDDEN"}))
    }
    let v = s
        .request(&json!({"op":"explain","summary":"total_revenue"}))
        .unwrap();
    assert!(v["explanation"].get("inputs").is_none());
}
#[test]
fn cli_input_unchanged() {
    let d = tempfile::tempdir().unwrap();
    let file = d.path().join("销售.asheet");
    std::fs::write(&file, SALES).unwrap();
    let mut child = Command::new(env!("CARGO_BIN_EXE_asheet"))
        .arg("request")
        .arg(&file)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    child
        .stdin
        .take()
        .unwrap()
        .write_all(preview(&open(SALES)).to_string().as_bytes())
        .unwrap();
    let result = child.wait_with_output().unwrap();
    assert!(result.status.success());
    let v: Value = serde_json::from_slice(&result.stdout).unwrap();
    assert_eq!(v["derived"][1]["after"], "19400.00");
    assert_eq!(std::fs::read_to_string(file).unwrap(), SALES);
    assert_eq!(std::fs::read_dir(d.path()).unwrap().count(), 1);
}

#[test]
fn sorted_keys_nulls_and_noop() {
    let s = open(&SALES.replace(
        "001,产品 A,100,20.00\n002,产品 B,200,30.00",
        "002,产品 B,200,30.00\n001,产品 A,100,20.00",
    ));
    let mut q = preview(&s);
    assert_eq!(s.request(&q).unwrap()["derived"][1]["after"], "19400.00");
    q["changes"][0]["set"] = json!("200");
    assert_eq!(s.request(&q).unwrap()["total"], 0);
    q["changes"][0]["set"] = Value::Null;
    let e = s.request(&q).unwrap_err();
    assert_eq!(e["cause"], "MISSING");
    assert_eq!(e["path"], json!(["revenue", "quantity"]));
    q["changes"][0] = json!({"key":"002","field":"product","expect":"产品 B","set":"=1+1"});
    let result = s.request(&q).unwrap();
    assert_eq!(result["counts"]["recomputedCells"], 0);
    assert_eq!(result["direct"][0]["after"], "=1+1");
}
#[test]
fn ordered_sum_and_atomic_pair() {
    let s = open(
        "@version 0.2\n@calculation decimal-v1\n@sheet sales\n@mode table\n@schema\nid:string:primary\nx:integer\ny:integer\n@data\n001,1,2\n002,0,1\n003,-1,2\n@formula\nz = x * 10000000000000000000000000000000000 + (y-2)\nratio = 1/(x+y)\n@summary\nt = SUM(z)\n",
    );
    let q =
        json!({"op":"preview","baseRevision":s.revision(),"changes":[change("002","y","1","3")]});
    let v = s.request(&q).unwrap();
    assert_eq!(v["counts"]["recomputedSummaries"], 1);
    assert_eq!(v["counts"]["derived"], 3);
    assert_eq!(v["derived"][2]["before"], "-1");
    assert_eq!(v["derived"][2]["after"], "0");
    let q = json!({"op":"preview","baseRevision":s.revision(),"changes":[change("001","x","1","-2"),change("001","y","2","3")]});
    assert!(s.request(&q).is_ok());
}
