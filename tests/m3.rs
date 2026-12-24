use asheet::{Access, Session, Store, import_csv, parse};
use serde_json::{Value, json};
use std::{
    fs,
    path::Path,
    sync::{Arc, Barrier},
};
const SALES: &str = include_str!("../examples/sales.asheet");
fn store(path: &Path, user: &str) -> Store {
    Store::open(path, user, Access::FULL).unwrap()
}
fn init(path: &Path) -> Store {
    let mut db = store(path, "alice");
    let b = parse(SALES.as_bytes()).unwrap();
    assert_eq!(db.import("demo", &b).unwrap()["revision"], 1);
    assert_eq!(db.import("demo", &b).unwrap_err()["code"], "BOOK_EXISTS");
    db
}
fn preview(base: i64, from: &str, to: &str) -> Value {
    json!({"op":"preview","book":"demo","baseRevision":base,"changes":[{"key":"002","field":"quantity","expect":{"number":from},"set":{"number":to}}]})
}
fn commit(p: &Value, id: &str) -> Value {
    json!({"op":"commit","book":"demo","baseRevision":p["baseRevision"],"previewId":p["previewId"],"requestId":id})
}
fn describe(db: &mut Store) -> Value {
    db.request(&json!({"op":"describe","book":"demo"})).unwrap()
}
#[test]
fn restart_retry_revert_and_history() {
    let d = tempfile::tempdir().unwrap();
    let path = d.path().join("books.db");
    let mut db = init(&path);
    let p = db.request(&preview(1, "200", "180")).unwrap();
    assert_eq!(p["derived"][1]["after"], "19400.00");
    assert_eq!(describe(&mut db)["revision"], 1);
    drop(db);
    let req = commit(&p, "r1");
    let receipt = store(&path, "alice").request(&req).unwrap();
    assert_eq!(receipt["revision"], 2);
    let mut db = store(&path, "alice");
    assert_eq!(db.request(&req).unwrap(), receipt);
    let query = json!({"op":"receipt","book":"demo","requestId":"r1"});
    assert_eq!(db.request(&query).unwrap(), receipt);
    assert_eq!(
        store(&path, "bob").request(&query).unwrap_err()["code"],
        "REQUEST_NOT_FOUND"
    );
    assert_eq!(
        db.request(&json!({"op":"head","book":"demo"})).unwrap()["revision"],
        2
    );
    let mut bad = req.clone();
    bad["previewId"] = json!("different");
    assert_eq!(db.request(&bad).unwrap_err()["code"], "REQUEST_ID_REUSED");
    assert_eq!(describe(&mut db)["summaries"]["total_revenue"], "19400.00");
    let undo = db
        .request(&json!({"op":"revert","book":"demo","targetRevision":2,"baseRevision":2}))
        .unwrap();
    assert_eq!(undo["derived"][1]["after"], "20000.00");
    assert_eq!(describe(&mut db)["revision"], 2);
    assert_eq!(db.request(&commit(&undo, "r2")).unwrap()["revision"], 3);
    assert_eq!(db.request(&req).unwrap(), receipt);
    assert_eq!(describe(&mut db)["summaries"]["total_revenue"], "20000.00");
    let page = db
        .request(&json!({"op":"history","book":"demo","limit":1}))
        .unwrap();
    assert_eq!(page["entries"][0]["undoOf"], 2);
    let page = db
        .request(&json!({"op":"history","book":"demo","cursor":page["nextCursor"]}))
        .unwrap();
    assert_eq!(page["entries"][0]["direct"][0]["after"], "180");
    assert_eq!(page["entries"].as_array().unwrap().len(), 2);
    assert_eq!(
        db.request(
            &json!({"op":"read","book":"demo","revision":2,"key":"002","fields":["quantity"]})
        )
        .unwrap()["rows"][0]["quantity"],
        "180"
    );
    assert_eq!(
        db.request(&json!({"op":"revert","book":"demo","targetRevision":2,"baseRevision":3}))
            .unwrap_err()["code"],
        "REVERT_CONFLICT"
    );
    let file = d.path().join("历史.asheet");
    db.export("demo", Some(2), &file, None).unwrap();
    assert_eq!(
        asheet::load(&file).unwrap().calculate().unwrap()["summary"]["total_revenue"],
        "19400.00"
    );
    assert!(
        db.export("demo", None, &d.path().join("missing/a"), None)
            .is_err()
    );
    assert_eq!(
        db.export("demo", None, &path, None).unwrap_err()["code"],
        "FORBIDDEN"
    );
    assert_eq!(describe(&mut db)["revision"], 3);
}
#[test]
fn concurrent_writers() {
    let d = tempfile::tempdir().unwrap();
    let path = d.path().join("books.db");
    let mut a = init(&path);
    let mut b = store(&path, "bob");
    let p = a.request(&preview(1, "200", "180")).unwrap();
    let q = b.request(&preview(1, "200", "190")).unwrap();
    assert_eq!(
        b.request(&commit(&p, "other")).unwrap_err()["code"],
        "PREVIEW_EXPIRED"
    );
    let gate = Arc::new(Barrier::new(2));
    let jobs = [(a, p), (b, q)].map(|(mut db, p)| {
        let gate = gate.clone();
        std::thread::spawn(move || {
            gate.wait();
            db.request(&commit(&p, "same-id"))
        })
    });
    let results = jobs.map(|j| j.join().unwrap());
    assert_eq!(results.iter().filter(|v| v.is_ok()).count(), 1);
    assert_eq!(
        results.into_iter().find_map(|v| v.err()).unwrap()["code"],
        "VERSION_CONFLICT"
    );
    assert_eq!(describe(&mut store(&path, "alice"))["revision"], 2);
}
#[test]
fn rollback_expiry_and_access() {
    let d = tempfile::tempdir().unwrap();
    let path = d.path().join("books.db");
    let mut db = init(&path);
    let query = preview(1, "200", "180");
    let p = db.request(&query).unwrap();
    db.request(&json!({"op":"cancel","book":"demo","previewId":p["previewId"]}))
        .unwrap();
    assert_eq!(
        db.request(&commit(&p, "r")).unwrap_err()["code"],
        "PREVIEW_EXPIRED"
    );
    let conn = rusqlite::Connection::open(&path).unwrap();
    let p = db.request(&query).unwrap();
    conn.execute("UPDATE previews SET expires=0", []).unwrap();
    assert_eq!(
        db.request(&commit(&p, "r")).unwrap_err()["code"],
        "PREVIEW_EXPIRED"
    );
    let p = db.request(&query).unwrap();
    let req = commit(&p, "r");
    let mut limited = Store::open(
        &path,
        "alice",
        Access {
            details: true,
            summaries: true,
            preview: false,
        },
    )
    .unwrap();
    assert_eq!(limited.request(&req).unwrap_err()["code"], "FORBIDDEN");
    conn.execute_batch("CREATE TRIGGER fail BEFORE INSERT ON requests BEGIN SELECT RAISE(ABORT,'simulated write failure'); END;").unwrap();
    assert_eq!(db.request(&req).unwrap_err()["code"], "STORAGE_ERROR");
    drop(db);
    let mut db = store(&path, "alice");
    assert_eq!(describe(&mut db)["revision"], 1);
    assert_eq!(
        db.request(&json!({"op":"history","book":"demo"})).unwrap()["entries"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
    conn.execute_batch("DROP TRIGGER fail").unwrap();
    assert_eq!(db.request(&req).unwrap()["revision"], 2);
}
#[test]
fn csv_preservation_and_safe_export() {
    let raw = "id,note,qty,price\r\n002,\"a,\"\"b\r\n@summary\",2,1.30\r\n@x,\"\",3,2\r\n003,,4,0\r\n004,\"=1,2\",2,3";
    let config = json!({"primary":"id","types":{"qty":"integer","price":"decimal(5,2)"}});
    let b = import_csv(raw.as_bytes(), &config).unwrap();
    let v = b.calculate().unwrap();
    assert_eq!(v["rows"][0]["note"], "a,\"b\n@summary");
    assert_eq!(v["rows"][1]["note"], "");
    assert!(v["rows"][2]["note"].is_null());
    let d = tempfile::tempdir().unwrap();
    let file = d.path().join("demo.csv");
    b.export_csv(&file, false, false).unwrap();
    assert_eq!(
        import_csv(&fs::read(&file).unwrap(), &config)
            .unwrap()
            .calculate()
            .unwrap(),
        v
    );
    let report = b.export_csv(&file, false, true).unwrap();
    assert_eq!(report["escaped"], 2);
    assert!(fs::read_to_string(&file).unwrap().contains("\"'=1,2\""));
    assert_eq!(b.calculate().unwrap(), v);
    let generated = import_csv(b"product,qty\nA,001\nA,001", &json!({"generateKey":true})).unwrap();
    let rows = generated.calculate().unwrap();
    assert_ne!(rows["rows"][0]["_id"], rows["rows"][1]["_id"]);
    assert_eq!(rows["rows"][0]["qty"], "001");
    assert_eq!(
        parse(generated.encode().as_bytes())
            .unwrap()
            .calculate()
            .unwrap(),
        rows
    );
    let sales = parse(SALES.as_bytes()).unwrap();
    sales.export_csv(&file, true, false).unwrap();
    assert!(
        fs::read_to_string(&file)
            .unwrap()
            .contains("002,产品 B,200,30.00,6000.00")
    );
}
fn sample(data: &str, rules: &str) -> String {
    format!(
        "@version 0.2\n@calculation decimal-v1\n@sheet data\n@mode table\n@schema\nid:string:primary\nx:decimal(8,3)\nok:boolean\n@data\n{data}{rules}\n"
    )
}
#[test]
fn functions_full_and_incremental() {
    let s = sample(
        "A,0,true\nB,-1.005,false\nC,1.005,true\n",
        "@formula\nzero = x=0\nv = IF(OR(zero,AND(ok,x>=2)),0,1/x)\nr = ROUND(x,2)\na = IF(x<>0,IF(x<0,1,2),0.00)\n@summary\nn = COUNT(x)\nb = COUNT(zero)\nlo = MIN(r)\nhi = MAX(r)\nav = AVERAGE(r)\ns = SUM(r)",
    );
    let b = parse(s.as_bytes()).unwrap();
    let v = b.calculate().unwrap();
    assert_eq!(v["rows"][0]["v"], "0");
    assert_eq!(v["rows"][0]["zero"], true);
    assert_eq!(v["rows"][1]["a"], "1.00");
    assert_eq!(
        v["summary"],
        json!({"n":"3","b":"0","lo":"-1.01","hi":"1.01","av":"0","s":"0.00"})
    );
    let session = Session::new(b, Access::FULL).unwrap();
    let p=session.request(&json!({"op":"preview","baseRevision":session.revision(),"changes":[{"key":"A","field":"x","expect":"0","set":"2.000"}]})).unwrap();
    let after = parse(s.replace("A,0,true", "A,2.000,true").as_bytes())
        .unwrap()
        .calculate()
        .unwrap();
    for diff in p["derived"].as_array().unwrap() {
        let expected = if let Some(k) = diff["summary"].as_str() {
            &after["summary"][k]
        } else {
            &after["rows"][0][diff["field"].as_str().unwrap()]
        };
        assert_eq!(&diff["after"], expected);
    }
    assert_eq!(p["counts"]["recomputedSummaries"], 6);
}
#[test]
fn lazy_types_errors_and_empty_aggregates() {
    for (formula, code) in [
        ("IF(x=0,0,unknown)", "INVALID_REFERENCE"),
        ("IF(x=0,0,z)", "CYCLE"),
        ("IF(x=0,0,ok)", "TYPE_ERROR"),
        ("ROUND(x,35)", "INVALID_ROUND_DIGITS"),
    ] {
        let s = sample("A,0,true\n", &format!("@formula\nz = {formula}"));
        assert_eq!(parse(s.as_bytes()).err().unwrap()["code"], code);
    }
    for op in ["AVERAGE", "MIN", "MAX"] {
        let s = sample("A,,false\n", &format!("@summary\nz = {op}(x)"));
        assert_eq!(
            parse(s.as_bytes()).unwrap().calculate().unwrap_err()["code"],
            "NO_DATA"
        );
    }
    let v = parse(sample("", "@summary\nn = COUNT(x)\ns = SUM(x)").as_bytes())
        .unwrap()
        .calculate()
        .unwrap();
    assert_eq!(v["summary"], json!({"n":"0","s":"0"}));
    let s = sample(
        "A,0.005,true\nB,0.005,false\n",
        "@formula\nr = ROUND(x,2)\n@summary\nrounded = SUM(r)\nraw = SUM(x)",
    );
    let v = parse(s.as_bytes()).unwrap().calculate().unwrap();
    assert_eq!(v["summary"]["rounded"], "0.02");
    assert_eq!(v["summary"]["raw"], "0.010");
}
#[test]
fn reimport_and_explain() {
    let d = tempfile::tempdir().unwrap();
    let path = d.path().join("books.db");
    let mut db = init(&path);
    let edited = parse(SALES.replace(",200,", ",180,").as_bytes()).unwrap();
    let p = db.preview_import("demo", 1, &edited).unwrap();
    assert_eq!(describe(&mut db)["revision"], 1);
    assert_eq!(
        db.request(&preview(1, "200", "180")).unwrap()["derived"],
        p["derived"]
    );
    db.request(&commit(&p, "import-1")).unwrap();
    let v = db
        .request(
            &json!({"op":"explain","book":"demo","summary":"total_revenue","key":"002","depth":2}),
        )
        .unwrap();
    assert_eq!(v["explanation"]["delta"], "-600.00");
    assert_eq!(v["actor"], "alice");
    assert_eq!(v["explanation"]["inputs"][0]["inputs"][0]["delta"], "-20");
    assert_eq!(
        db.preview_import("demo", 1, &edited).unwrap_err()["code"],
        "VERSION_CONFLICT"
    );
    let changed = parse(
        SALES
            .replace("quantity * price", "quantity + price")
            .as_bytes(),
    )
    .unwrap();
    assert_eq!(
        db.preview_import("demo", 2, &changed).unwrap_err()["code"],
        "STRUCTURE_CHANGED"
    );
}
#[test]
fn failed_try_keeps_state() {
    let d = tempfile::tempdir().unwrap();
    let path = d.path().join("books.db");
    let mut db = store(&path, "alice");
    let b = parse(
        SALES
            .replace("quantity * price", "price / quantity")
            .as_bytes(),
    )
    .unwrap();
    db.import("demo", &b).unwrap();
    let base = describe(&mut db);
    let e = db.request(&preview(1, "200", "0")).unwrap_err();
    assert_eq!(e["cause"], "DIV_BY_ZERO");
    let mut q = preview(1, "200", "180");
    q["maxBytes"] = json!(50);
    assert_eq!(db.request(&q).unwrap_err()["code"], "LIMIT_EXCEEDED");
    assert_eq!(describe(&mut db), base);
    let count: i64 = rusqlite::Connection::open(path)
        .unwrap()
        .query_row("SELECT COUNT(*) FROM previews", [], |r| r.get(0))
        .unwrap();
    assert_eq!(count, 0);
}
#[test]
fn abrupt_exit_recovery() {
    if let Some(file) = std::env::var_os("ASHEET_TEST_CRASH_DB") {
        let db = rusqlite::Connection::open(file).unwrap();
        db.execute_batch("PRAGMA cache_size=1; BEGIN IMMEDIATE; UPDATE books SET head=9; UPDATE revisions SET snapshot=zeroblob(2000000);").unwrap();
        std::process::exit(77)
    }
    let d = tempfile::tempdir().unwrap();
    let file = d.path().join("db");
    drop(init(&file));
    let status = std::process::Command::new(std::env::current_exe().unwrap())
        .args(["--exact", "abrupt_exit_recovery"])
        .env("ASHEET_TEST_CRASH_DB", &file)
        .status()
        .unwrap();
    assert_eq!(status.code(), Some(77));
    let v = describe(&mut store(&file, "alice"));
    assert_eq!(v["revision"], 1);
    assert_eq!(v["summaries"]["total_revenue"], "20000.00");
}
#[test]
fn paged_preview_and_unrelated_edit() {
    let d = tempfile::tempdir().unwrap();
    let mut db = init(&d.path().join("db"));
    let mut q = preview(1, "200", "180");
    q["limit"] = json!(1);
    let p = db.request(&q).unwrap();
    q["cursor"] = p["nextCursor"].clone();
    let second = db.request(&q).unwrap();
    assert_eq!(p["previewId"], second["previewId"]);
    db.request(&commit(&p, "a")).unwrap();
    let mut q = preview(2, "100", "110");
    q["changes"][0]["key"] = json!("001");
    let p = db.request(&q).unwrap();
    db.request(&commit(&p, "b")).unwrap();
    let undo = db
        .request(&json!({"op":"revert","book":"demo","baseRevision":3,"targetRevision":2}))
        .unwrap();
    db.request(&commit(&undo, "c")).unwrap();
    assert_eq!(describe(&mut db)["summaries"]["total_revenue"], "20200.00");
}
