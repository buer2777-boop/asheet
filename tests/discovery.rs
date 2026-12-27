use asheet::{Access, Session, parse};
use serde_json::json;

fn sheet(access: Access) -> Session {
    let data = include_str!("../examples/sales.asheet").replace("产品 C", "产品 A");
    Session::new(parse(data.as_bytes()).unwrap(), access).unwrap()
}

#[test]
fn empty_missing_and_quoted_empty_are_distinct() {
    let header = "@version 0.2\n@calculation decimal-v1\n@sheet sample\n@mode table\n@schema\nid:string:primary\nlabel:string\n@data\n";
    for (body, expected) in [
        ("", json!([])),
        (
            "01,\n02,\"\"\n03,中文\n04,\n05,\"\"\n",
            json!([null, "", "中文"]),
        ),
    ] {
        let src = format!("{header}{body}");
        let s = Session::new(parse(src.as_bytes()).unwrap(), Access::FULL).unwrap();
        let result = s
            .request(&json!({"op":"distinct","field":"label"}))
            .unwrap();
        assert_eq!(result["values"], expected);
        let profile = s
            .request(&json!({"op":"profile","fields":["label"]}))
            .unwrap();
        assert_eq!(
            profile["fields"]["label"],
            json!({"values":expected,"complete":true})
        );
    }
}

#[test]
fn response_budget_includes_metadata_and_escaping() {
    let s = sheet(Access::FULL);
    let mut q = json!({"op":"profile","fields":["product","price"]});
    let expected = s.request(&q).unwrap();
    let bytes = expected.to_string().len();
    q["maxBytes"] = json!(bytes);
    assert_eq!(s.request(&q).unwrap(), expected);
    q["maxBytes"] = json!(bytes - 1);
    assert_eq!(s.request(&q).unwrap_err()["code"], "LIMIT_EXCEEDED");
}

#[test]
fn profile_is_bounded_per_column_and_ordered() {
    let s = sheet(Access::FULL);
    let fields = json!(["product", "id", "revenue"]);
    let out = s
        .request(&json!({"op":"profile","fields":fields,"limit":2}))
        .unwrap();
    assert_eq!(out["records"], 3);
    assert_eq!(
        out["fields"],
        json!({
            "product":{"values":["产品 A","产品 B"],"complete":true},
            "id":{"values":["001","002"],"complete":false},
            "revenue":{"values":["2000.00","6000.00"],"complete":false}
        })
    );
    let values = s
        .request(&json!({"op":"distinct","field":"product","limit":2}))
        .unwrap();
    assert_eq!(values["values"], out["fields"]["product"]["values"]);
    assert_eq!(values["revision"], s.revision());
    let ops = s.request(&json!({"op":"describe"})).unwrap();
    for op in ["distinct", "profile"] {
        assert!(ops["operations"].as_array().unwrap().contains(&json!(op)));
    }
}

#[test]
fn discovery_fails_closed() {
    let s = sheet(Access::FULL);
    for (q, code) in [
        (
            json!({"op":"distinct","field":"id","limit":2}),
            "LIMIT_EXCEEDED",
        ),
        (
            json!({"op":"profile","fields":["id"],"limit":257}),
            "LIMIT_EXCEEDED",
        ),
        (
            json!({"op":"profile","fields":["id"],"maxBytes":8}),
            "LIMIT_EXCEEDED",
        ),
        (json!({"op":"profile","fields":[]}), "INVALID_REQUEST"),
        (
            json!({"op":"profile","fields":["id","id"]}),
            "INVALID_REQUEST",
        ),
        (
            json!({"op":"distinct","field":"total_revenue"}),
            "INVALID_REFERENCE",
        ),
        (
            json!({"op":"distinct","field":"id","filter":{}}),
            "INVALID_REQUEST",
        ),
        (
            json!({"op":"profile","fields":["id"],"revision":"stale"}),
            "VERSION_CONFLICT",
        ),
    ] {
        assert_eq!(s.request(&q).unwrap_err()["code"], code, "{q}");
    }
    let restricted = sheet(Access {
        details: false,
        summaries: true,
        preview: false,
    });
    for q in [
        json!({"op":"distinct","field":"id"}),
        json!({"op":"profile","fields":["id"]}),
    ] {
        assert_eq!(restricted.request(&q).unwrap_err()["code"], "FORBIDDEN");
        assert!(
            !restricted.request(&json!({"op":"describe"})).unwrap()["operations"]
                .as_array()
                .unwrap()
                .contains(&q["op"])
        );
    }
}
