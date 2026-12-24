use asheet::parse;

const SALES: &str = include_str!("../examples/sales.asheet");
#[test]
fn bad_declarations_and_types() {
    for (from, to, code) in [
        ("decimal-v1", "binary", "UNSUPPORTED_CALCULATION"),
        ("product:string", "id:string", "DUPLICATE_NAME"),
        ("product:string", "SUM:string", "INVALID_NAME"),
        ("product:string", "2a:string", "INVALID_NAME"),
        ("product:string", "product:string:primary", "INVALID_KEY"),
        ("decimal(18,2)", "decimal(2,3)", "INVALID_DECIMAL_TYPE"),
        ("decimal(18,2)", "decimal(3,2)", "PRECISION_EXCEEDED"),
        ("product:string", "product:date", "INVALID_VALUE"),
        ("product:string", "product:boolean", "INVALID_VALUE"),
        ("@formula", "@schema", "INVALID_SECTION"),
        ("@data", "@data\n@bad", "INVALID_SECTION"),
        ("quantity * price", "1+", "INVALID_FORMULA"),
        ("quantity * price", "1+2)", "INVALID_FORMULA"),
        ("quantity * price", "(1+2", "INVALID_FORMULA"),
        (
            "quantity * price",
            "12345678901234567890123456789012345",
            "PRECISION_EXCEEDED",
        ),
        ("001,", "@x,", "INVALID_SECTION"),
        ("产品 A", "\"a\"b", "INVALID_CSV"),
    ] {
        let s = SALES.replace(from, to);
        let e = parse(s.as_bytes())
            .err()
            .unwrap_or_else(|| panic!("accepted {to}"));
        assert_eq!(e["code"], code, "{to}: {e}");
    }
    assert_eq!(parse(&[0xff]).err().unwrap()["code"], "INVALID_UTF8");
    let deep = SALES.replace("quantity * price", &format!("{}1", "-".repeat(80)));
    assert_eq!(
        parse(deep.as_bytes()).err().unwrap()["code"],
        "LIMIT_EXCEEDED"
    );
}
#[test]
fn dates_and_numeric_keys() {
    let s = SALES
        .replace("id:string", "id:integer")
        .replace("product:string", "product:date")
        .replace("产品 A", "2000-02-29")
        .replace("产品 B", "2025-01-31")
        .replace("产品 C", "2024-12-31");
    assert!(parse(s.as_bytes()).is_ok());
    for (bad, code) in [
        (s.replace("003,", "1,"), "DUPLICATE_KEY"),
        (s.replace("2000", "1900"), "INVALID_VALUE"),
        (s.replace("01-31", "04-31"), "INVALID_VALUE"),
    ] {
        assert_eq!(parse(bad.as_bytes()).err().unwrap()["code"], code);
    }
}
#[test]
fn diagnostics() {
    let s = SALES
        .replace("产品 A", "\"产品\nA\"")
        .replace("30.00", "oops");
    let e = parse(s.as_bytes()).err().unwrap();
    assert_eq!(e["line"], 13);
    assert_eq!(e["column"], 14);
    assert_eq!(e["record"], 2);
    assert_eq!(e["field"], "price");
    let s = SALES.replace("quantity * price", "price / (quantity - 200)");
    let e = parse(s.as_bytes()).unwrap().calculate().unwrap_err();
    assert_eq!(e["key"], "002");
    assert_eq!(e["field"], "revenue");
    assert_eq!(e["code"], "DIV_BY_ZERO");
    let s = SALES.replace("quantity * price", "x\nx=y\ny=x");
    assert_eq!(parse(s.as_bytes()).err().unwrap()["reason"], "x -> y -> x");
}
#[test]
fn arithmetic_and_nulls() {
    let s = SALES
        .replace("20.00", "-2")
        .replace("30.00", "0.32")
        .replace("40.00", "")
        .replace("quantity * price", "100/5/2 + 2*3 - 2 - 1")
        .replace("SUM(revenue)", "SUM(price)");
    let v = parse(s.as_bytes()).unwrap().calculate().unwrap();
    assert_eq!(v["summary"]["total_revenue"], "-1.68");
    assert_eq!(v["rows"][0]["revenue"], "13");
    let s = format!(
        "{}@data\n@summary\nx = SUM(price)",
        SALES.split("@data").next().unwrap()
    );
    assert_eq!(
        parse(s.as_bytes()).unwrap().calculate().unwrap()["summary"]["x"],
        "0"
    );
}
#[test]
fn atomic_replacement() {
    let d = tempfile::tempdir().unwrap();
    let f = d.path().join("sales.asheet");
    std::fs::write(&f, "previous").unwrap();
    let b = parse(SALES.as_bytes()).unwrap();
    b.save_as(&f).unwrap();
    assert_eq!(std::fs::read_to_string(&f).unwrap(), b.encode());
    let invalid = SALES.replace("quantity * price", "1/0");
    assert!(parse(invalid.as_bytes()).unwrap().save_as(&f).is_err());
    assert_eq!(std::fs::read_to_string(&f).unwrap(), b.encode());
    assert!(b.save_as(&d.path().join("missing").join("file")).is_err());
    assert_eq!(std::fs::read_dir(d.path()).unwrap().count(), 1);
}
