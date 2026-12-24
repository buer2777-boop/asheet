use asheet::parse;
use serde_json::Value;
use std::process::Command;
const SALES: &str = include_str!("../examples/sales.asheet");
fn calc(s: &str) -> Value {
    parse(s.as_bytes()).unwrap().calculate().unwrap()
}
fn small(body: &str) -> String {
    format!("{}{}", SALES.split("id:string").next().unwrap(), body)
}
#[test]
fn sales() {
    assert_eq!(
        calc(SALES),
        serde_json::from_str::<Value>(include_str!("sales.json")).unwrap()
    );
    assert_eq!(
        calc(&SALES.replace("@formula", "004,产品 D,10,5.00\n@formula"))["summary"]["total_revenue"],
        "20050.00"
    );
}
#[test]
fn invalid_files() {
    for (data, code, line) in [
        (
            include_str!("fixtures/duplicate.asheet"),
            "DUPLICATE_KEY",
            13,
        ),
        (include_str!("fixtures/scale.asheet"), "SCALE_EXCEEDED", 12),
        (
            include_str!("fixtures/reference.asheet"),
            "INVALID_REFERENCE",
            15,
        ),
    ] {
        let e = parse(data.as_bytes()).err().unwrap();
        assert_eq!(e["code"], code);
        assert_eq!(e["line"], line);
    }
}
#[test]
fn exact() {
    let s = small(
        "id:string:primary\n@data\n002\n@formula\nz = x + y\nx = 0.1 + 0.2\ny = -(2+3)*4/2\nthird = 1/3\nlow = 1000000000000000000000000000000000 + 0.5\nhigh = 1000000000000000000000000000000001 + 0.5",
    );
    let r = &calc(&s)["rows"][0];
    assert_eq!(r["z"], "-9.7");
    assert_eq!(r["third"], format!("0.{}", "3".repeat(34)));
    assert_eq!(r["low"], "1000000000000000000000000000000000.0");
    assert_eq!(r["high"], "1000000000000000000000000000000002.0");
}
#[test]
fn roundtrip() {
    let s = small(
        "编号:string:primary\n文本:string\n日期:date\n标志:boolean\n@data\n\"@x\",\"a,\"\"b\n@formula\",2024-02-29,true\n002,\"\",,false\n003,,,\n004,=1+1,,\n@summary\n合计 = SUM(文本)\n",
    );
    let b = parse(s.replace('\n', "\r\n").as_bytes()).unwrap();
    let out = b.encode();
    assert!(!out.contains('\r'));
    let v = calc(&out);
    assert_eq!(v, b.calculate().unwrap());
    assert_eq!(v["rows"][0]["文本"], "a,\"b\n@formula");
    assert_eq!(v["rows"][1]["文本"], "");
    assert!(v["rows"][2]["文本"].is_null());
    assert_eq!(v["rows"][3]["文本"], "=1+1");
    assert_eq!(v["summary"]["合计"], "0");
}
#[test]
fn failures() {
    for (from, to, code) in [
        ("0.2", "0.3", "UNSUPPORTED_VERSION"),
        ("table", "grid", "UNSUPPORTED_MODE"),
        ("001,", "\"\",", "INVALID_KEY"),
        ("产品 A", "\"oops", "INVALID_CSV"),
        ("产品 A", "a,b", "COLUMN_COUNT"),
        ("quantity * price", "product + 1", "TYPE_ERROR"),
        ("quantity * price", "a\na = revenue", "CYCLE"),
        ("SUM(", "MEDIAN(", "UNKNOWN_FUNCTION"),
        ("quantity * price", "1/0", "DIV_BY_ZERO"),
        (",200,", ",,", "MISSING"),
    ] {
        let s = SALES.replace(from, to);
        let e = parse(s.as_bytes()).and_then(|b| b.calculate()).unwrap_err();
        assert_eq!(e["code"], code, "{e}");
    }
}
#[test]
fn cli() {
    let d = tempfile::tempdir().unwrap();
    let f = d.path().join("销售 表.asheet");

    let mut cmd = Command::new(env!("CARGO_BIN_EXE_asheet"));
    let o = cmd
        .args(["save-as", "examples/sales.asheet"])
        .arg(&f)
        .output()
        .unwrap();
    assert!(o.status.success());
    for op in ["validate", "calculate"] {
        let o = Command::new(env!("CARGO_BIN_EXE_asheet"))
            .arg(op)
            .arg(&f)
            .output()
            .unwrap();
        assert!(o.status.success());
        let v: Value = serde_json::from_slice(&o.stdout).unwrap();
        if op == "calculate" {
            assert_eq!(v, calc(SALES))
        } else {
            assert_eq!(v["valid"], true)
        }
    }
    let old = std::fs::read(&f).unwrap();
    let o = Command::new(env!("CARGO_BIN_EXE_asheet"))
        .args(["save-as", "tests/fixtures/scale.asheet"])
        .arg(&f)
        .output()
        .unwrap();
    assert!(!o.status.success());
    assert!(o.stdout.is_empty());
    assert_eq!(std::fs::read(f).unwrap(), old);
}
