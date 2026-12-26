use asheet::{Access, Session, parse};
use serde_json::{Value, json};
use std::{
    fs,
    io::{BufRead, BufReader, Write},
    process::{Command, Stdio},
};
const SALES: &str = include_str!("../examples/sales.asheet");

#[test]
fn file_stream_is_bounded_recovers_and_pins_revision() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("input.asheet");
    fs::write(&path, SALES).unwrap();
    let mut p = Command::new(env!("CARGO_BIN_EXE_asheet"))
        .arg("session")
        .arg(&path)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut input = p.stdin.take().unwrap();
    let mut reader = BufReader::new(p.stdout.take().unwrap());
    let mut exchange = |msg: &str| {
        write!(input, "{msg}\r\n").unwrap();
        let mut s = String::new();
        reader.read_line(&mut s).unwrap();
        serde_json::from_str::<Value>(&s).unwrap()
    };
    let describe = r#"{"op":"describe"}"#;
    let a = exchange(describe);
    assert_eq!(a["result"]["summaries"]["total_revenue"], "20000.00");
    fs::write(&path, SALES.replace("200,30.00", "0,30.00")).unwrap();
    assert_eq!(exchange("{")["error"]["code"], "INVALID_REQUEST");
    assert_eq!(
        exchange(&"x".repeat(2 << 20))["error"]["code"],
        "LIMIT_EXCEEDED"
    );
    assert_eq!(
        exchange(&format!(
            "{describe}{}",
            " ".repeat(1048576 - describe.len())
        )),
        a
    );
    assert_eq!(exchange(describe), a);
    drop(input);
    assert!(p.wait().unwrap().success());
}

#[test]
fn managed_stream_observes_external_commit() {
    let dir = tempfile::tempdir().unwrap();
    let command = || {
        let mut c = Command::new(env!("CARGO_BIN_EXE_asheet"));
        c.env("ASHEET_HOME", dir.path());
        c
    };
    assert!(
        command()
            .args(["import", "examples/sales.asheet", "--book", "demo"])
            .output()
            .unwrap()
            .status
            .success()
    );
    let mut p = command()
        .arg("session")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut input = p.stdin.take().unwrap();
    let mut reader = BufReader::new(p.stdout.take().unwrap());
    let mut exchange = |v: Value| {
        writeln!(input, "{v}").unwrap();
        let mut s = String::new();
        reader.read_line(&mut s).unwrap();
        serde_json::from_str::<Value>(&s).unwrap()
    };
    let describe = json!({"op":"describe","book":"demo"});
    assert_eq!(exchange(describe.clone())["result"]["revision"], 1);
    let preview = json!({"op":"preview","book":"demo","baseRevision":1,"changes":[{"key":"002","field":"quantity","expect":"200","set":"180"}]});
    let token = exchange(preview.clone())["result"]["previewId"].clone();
    let commit = json!({"op":"commit","book":"demo","requestId":"external","previewId":token,"baseRevision":1});
    let mut other = command()
        .arg("request")
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .spawn()
        .unwrap();
    writeln!(other.stdin.take().unwrap(), "{commit}").unwrap();
    assert!(other.wait().unwrap().success());
    let current = exchange(describe.clone());
    assert_eq!(current["result"]["revision"], 2);
    assert_eq!(current["result"]["summaries"]["total_revenue"], "19400.00");
    let old = exchange(json!({"op":"describe","book":"demo","revision":1}));
    assert_eq!(old["result"]["summaries"]["total_revenue"], "20000.00");
    assert_eq!(exchange(describe), current);
    assert_eq!(exchange(preview)["error"]["code"], "VERSION_CONFLICT");
    assert_eq!(exchange(commit)["result"]["revision"], 2);
    drop(input);
    assert!(p.wait().unwrap().success());
}

#[test]
fn sums_match_ordered_folds_for_missing_rounding_and_duplicates() {
    let large = "9999999999999999999999999999999999";
    for (a, b, c, new) in [
        ("1", "2", "3", "-5"),
        ("1", "2", "3", large),
        (large, "1", "-2", "1"),
        ("1", "", "3", "4"),
        ("1", "2", "3", ""),
    ] {
        let source = format!(
            "@version 0.2\n@calculation decimal-v1\n@sheet test\n@mode table\n@schema\nid:string:primary\nx:decimal(34,0)\n@data\na,{a}\nb,{b}\nc,{c}\n@summary\ns = SUM(x)\ns2 = SUM(x)\nn = COUNT(x)\n"
        );
        let s = Session::new(parse(source.as_bytes()).unwrap(), Access::FULL).unwrap();
        let expected = parse(
            source
                .replace(&format!("c,{c}"), &format!("c,{new}"))
                .as_bytes(),
        )
        .unwrap()
        .calculate()
        .unwrap();
        let set = if new.is_empty() {
            Value::Null
        } else {
            json!(new)
        };
        let r=s.request(&json!({"op":"preview","baseRevision":s.revision(),"changes":[{"key":"c","field":"x","expect":c,"set":set}]})).unwrap();
        assert_eq!(r["counts"]["recomputedSummaries"], 3);
        let mut sums = s.request(&json!({"op":"describe"})).unwrap()["summaries"].clone();
        for change in r["derived"].as_array().unwrap() {
            sums[change["summary"].as_str().unwrap()] = change["after"].clone();
        }
        assert_eq!(sums, expected["summary"]);
    }
}
