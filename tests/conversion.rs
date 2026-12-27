use serde_json::Value;
use std::{
    fs,
    io::Write,
    path::Path,
    process::{Command, Stdio},
};

fn invoke(dir: &Path, args: &[&str], stdin: &str, ok: bool) -> Value {
    let mut p = Command::new(env!("CARGO_BIN_EXE_asheet"))
        .args(args)
        .current_dir(dir)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    p.stdin.take().unwrap().write_all(stdin.as_bytes()).unwrap();
    let out = p.wait_with_output().unwrap();
    assert_eq!(out.status.success(), ok, "{args:?} {out:?}");
    serde_json::from_slice(if ok { &out.stdout } else { &out.stderr }).unwrap()
}

#[test]
fn all_formats() {
    let tmp = tempfile::tempdir().unwrap();
    let d = tmp.path();
    let csv = "id,name\n001,\"a,b\"\n002,=1+2\n003,中文\n";
    fs::write(d.join("in.csv"), csv).unwrap();
    invoke(d, &["convert", "in.csv", "out.xlsx"], "", true);
    invoke(
        d,
        &["convert", "--json"],
        r#"{"input":"out.xlsx","output":"data.asheet","key":"id"}"#,
        true,
    );
    invoke(d, &["validate", "data.asheet"], "", true);
    invoke(d, &["convert", "data.asheet", "back.csv"], "", true);
    assert_eq!(fs::read_to_string(d.join("back.csv")).unwrap(), csv);
    let info = invoke(d, &["convert", "in.csv", "other.asheet"], "", true);
    assert_eq!(info["generatedKey"], true);
    invoke(d, &["convert", "data.asheet", "back.xlsx"], "", true);
    let receipt = invoke(d, &["convert", "back.xlsx", "safe.csv", "--safe"], "", true);
    assert_eq!(receipt["escaped"], 1);
    assert_eq!(
        fs::read_to_string(d.join("safe.csv")).unwrap(),
        csv.replace("=1", "'=1")
    );
    assert_eq!(
        invoke(d, &["convert", "back.xlsx", "in.csv"], "", false)["code"],
        "OUTPUT_EXISTS"
    );
    assert_eq!(fs::read_to_string(d.join("in.csv")).unwrap(), csv);
    assert_eq!(
        invoke(
            d,
            &["convert", "--json"],
            r#"{"input":"in.csv","output":"bad.xlsx","unexpected":true}"#,
            false
        )["code"],
        "INVALID_REQUEST"
    );
    assert!(!d.join("bad.xlsx").exists());
}

#[test]
fn explicit_sheet_and_formula_guard() {
    let tmp = tempfile::tempdir().unwrap();
    let d = tmp.path();
    let mut wb = rust_xlsxwriter::Workbook::new();
    wb.add_worksheet().write_formula(1, 0, "=1+1").unwrap();
    wb.add_worksheet()
        .write_string(0, 0, "id")
        .unwrap()
        .write_number(1, 0, 42)
        .unwrap();
    wb.save(d.join("multi.xlsx")).unwrap();
    assert_eq!(
        invoke(d, &["convert", "multi.xlsx", "out.csv"], "", false)["code"],
        "SHEET_REQUIRED"
    );
    let err = invoke(
        d,
        &["convert", "multi.xlsx", "out.csv", "--sheet", "Sheet1"],
        "",
        false,
    );
    assert_eq!(err["code"], "FORMULA_CELL");
    assert_eq!(err["row"], 2);
    invoke(
        d,
        &["convert", "multi.xlsx", "out.csv", "--sheet", "Sheet2"],
        "",
        true,
    );
    assert_eq!(fs::read_to_string(d.join("out.csv")).unwrap(), "id\n42\n");
}

#[test]
fn project_skills() {
    let tmp = tempfile::tempdir().unwrap();
    let d = tmp.path();
    for (args, folder) in [
        (&["agent", "install"][..], ".agents/skills"),
        (
            &[
                "agent",
                "install",
                "--skills-dir",
                "./project/custom skills",
            ][..],
            "project/custom skills",
        ),
    ] {
        assert_eq!(invoke(d, args, "", true)["status"], "installed");
        assert_eq!(invoke(d, args, "", true)["status"], "unchanged");
        let path = d.join(folder).join("asheet/SKILL.md");
        assert_eq!(
            fs::read_to_string(&path).unwrap(),
            include_str!("../scripts/skills/asheet/SKILL.md").replace("\r\n", "\n")
        );
        fs::write(&path, "custom").unwrap();
        assert_eq!(invoke(d, args, "", false)["code"], "SKILL_CONFLICT");
        assert_eq!(fs::read_to_string(path).unwrap(), "custom");
    }
}

#[test]
fn skill_destination_stays_in_project() {
    let tmp = tempfile::tempdir().unwrap();
    let d = tmp.path();
    let absolute = d.join("absolute");
    for dir in ["", "..", "nested/../../other", absolute.to_str().unwrap()] {
        assert_eq!(
            invoke(d, &["agent", "install", "--skills-dir", dir], "", false)["code"],
            "INVALID_DIRECTORY"
        );
    }
    assert!(!d.join("nested").exists());
    assert!(!absolute.exists());
    assert!(
        invoke(d, &["version", "--json"], "", true)["cli"]
            .as_array()
            .unwrap()
            .contains(&serde_json::json!("agent-install-v2"))
    );
}
