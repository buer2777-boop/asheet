//! Single-table, local file conversion for CLI and JSON callers.
use asheet::{Result, io_error};
use calamine::{Data, DataRef, Reader, Xlsx};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    fs,
    io::{Cursor, Read},
    path::{Path, PathBuf},
};

const MAX: u64 = 32 * 1024 * 1024;
const CELLS: usize = 2_000_000;
fn limit() -> Value {
    json!({"code":"LIMIT_EXCEEDED"})
}
fn format_error(e: impl std::fmt::Display) -> Value {
    json!({"code":"CONVERSION_ERROR","reason":e.to_string()})
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Options {
    input: PathBuf,
    output: PathBuf,
    sheet: Option<String>,
    key: Option<String>,
    schema: Option<PathBuf>,
    #[serde(default)]
    results: bool,
    #[serde(default)]
    safe: bool,
}
fn options(args: &[&str]) -> Result<Options> {
    let value = match args {
        ["--json"] => super::read_json(std::io::stdin())?,
        [input, output, rest @ ..] => {
            let mut v = json!({"input":input,"output":output});
            let mut flags = rest.iter();
            while let Some(flag) = flags.next() {
                let name = flag.strip_prefix("--").ok_or_else(super::usage)?;
                if v.get(name).is_some() {
                    return Err(super::usage());
                }
                v[name] = match name {
                    "safe" | "results" => json!(true),
                    "sheet" | "key" | "schema" => json!(flags.next().ok_or_else(super::usage)?),
                    _ => return Err(super::usage()),
                };
            }
            v
        }
        _ => return Err(super::usage()),
    };
    serde_json::from_value(value)
        .map_err(|e| json!({"code":"INVALID_REQUEST","reason":e.to_string()}))
}
fn extension(path: &Path) -> Result<String> {
    let s = path
        .extension()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    match s.as_str() {
        "asheet" | "csv" | "xlsx" => Ok(s),
        _ => Err(json!({"code":"UNSUPPORTED_FORMAT","path":path})),
    }
}

pub fn run(args: &[&str]) -> Result<Value> {
    let o = options(args)?;
    let from = extension(&o.input)?;
    let to = extension(&o.output)?;
    if from == to
        || (o.sheet.is_some() && from != "xlsx")
        || (o.results && from != "asheet")
        || (o.safe && to != "csv")
        || (o.schema.is_some() && o.key.is_some())
        || (to != "asheet" && (o.schema.is_some() || o.key.is_some()))
    {
        return Err(super::usage());
    }
    let exists = || json!({"code":"OUTPUT_EXISTS","path":o.output});
    if o.output.try_exists().map_err(io_error)? {
        return Err(exists());
    }
    let parent = o
        .output
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    let work = tempfile::tempdir_in(parent).map_err(io_error)?;
    let staged = work.path().join(format!("table.{to}"));
    let mut report = json!({"input":o.input,"output":o.output,"from":from,"to":to,"losses":[]});
    let bytes = match from.as_str() {
        "asheet" => {
            let csv = work.path().join("table.csv");
            let info = asheet::load(&o.input)?.export_csv(&csv, o.results, o.safe)?;
            report
                .as_object_mut()
                .unwrap()
                .extend(info.as_object().unwrap().clone());
            report.as_object_mut().unwrap().remove("format");
            fs::read(csv).map_err(io_error)?
        }
        _ => {
            let mut buf = Vec::new();
            fs::File::open(&o.input)
                .map_err(io_error)?
                .take(MAX + 1)
                .read_to_end(&mut buf)
                .map_err(io_error)?;
            if buf.len() as u64 > MAX {
                return Err(limit());
            }
            if from == "xlsx" {
                read_xlsx(&buf, &o, &mut report)?
            } else {
                buf
            }
        }
    };
    match to.as_str() {
        "asheet" => {
            let schema = if let Some(path) = o.schema {
                super::read_json(fs::File::open(path).map_err(io_error)?)?
            } else if let Some(key) = o.key {
                json!({"primary":key})
            } else {
                json!({"generateKey":true})
            };
            report["generatedKey"] = json!(schema["generateKey"] == true);
            asheet::import_csv(&bytes, &schema)?.save_as(&staged)?;
        }
        "xlsx" => write_xlsx(&bytes, &staged, &mut report)?,
        _ => fs::write(&staged, bytes).map_err(io_error)?,
    }
    report["bytes"] = json!(fs::metadata(&staged).map_err(io_error)?.len());
    let tmp = tempfile::TempPath::try_from_path(staged).map_err(io_error)?;
    tmp.persist_noclobber(&o.output).map_err(|e| {
        if e.error.kind() == std::io::ErrorKind::AlreadyExists {
            exists()
        } else {
            io_error(e.error)
        }
    })?;
    Ok(report)
}

fn write_xlsx(bytes: &[u8], path: &Path, report: &mut Value) -> Result<()> {
    let mut wb = rust_xlsxwriter::Workbook::new();
    let ws = wb.add_worksheet();
    let mut rows = 0;
    for record in csv::ReaderBuilder::new()
        .has_headers(false)
        .from_reader(bytes)
        .records()
    {
        let record = record.map_err(format_error)?;
        if (rows + 1) * record.len() > CELLS || record.len() > 16384 || rows >= 1048576 {
            return Err(limit());
        }
        for (c, text) in record.iter().enumerate() {
            ws.write_string(rows as u32, c as u16, text)
                .map_err(format_error)?;
        }
        rows += 1;
    }
    if rows == 0 {
        return Err(json!({"code":"EMPTY_TABLE"}));
    }
    report["records"] = json!(rows);
    report["cellType"] = json!("text");
    report["losses"]
        .as_array_mut()
        .unwrap()
        .push(json!("emptyVsNull"));
    wb.save(path).map_err(format_error)?;
    Ok(())
}

fn read_xlsx(bytes: &[u8], o: &Options, report: &mut Value) -> Result<Vec<u8>> {
    let mut zip = zip::ZipArchive::new(Cursor::new(bytes)).map_err(format_error)?;
    let mut budget = MAX * 4;
    for i in 0..zip.len() {
        budget = budget
            .checked_sub(zip.by_index_raw(i).map_err(format_error)?.size())
            .ok_or_else(limit)?;
    }
    let mut book = Xlsx::new(Cursor::new(bytes)).map_err(format_error)?;
    let names = book.sheet_names();
    let name = match (&o.sheet, names.as_slice()) {
        (Some(s), _) if names.contains(s) => s,
        (None, [s]) => s,
        _ => return Err(json!({"code":"SHEET_REQUIRED","sheets":names})),
    };
    let mut reader = book.worksheet_cells_reader(name).map_err(format_error)?;
    let mut rows: Vec<Vec<String>> = Vec::new();
    let mut width = 0;
    let mut risky = 0;
    let mut size = 0;
    while let Some(cell) = reader.next_cell_with_formula().map_err(format_error)? {
        let (r, c) = (cell.pos.0 as usize, cell.pos.1 as usize);
        let reject = |code: &str| json!({"code":code,"sheet":name,"row":r+1,"column":c+1});
        if cell.formula.is_some() {
            return Err(reject("FORMULA_CELL"));
        }
        let string = matches!(cell.value, DataRef::String(_) | DataRef::SharedString(_));
        let mut text = match cell.value {
            DataRef::Empty => continue,
            DataRef::Error(_) => return Err(reject("ERROR_CELL")),
            DataRef::DateTime(d) if d.is_datetime() => {
                let (y, m, day, h, min, s, ms) = d.to_ymd_hms_milli();
                let date = format!("{y:04}-{m:02}-{day:02}");
                if (h, min, s, ms) == (0, 0, 0, 0) {
                    date
                } else {
                    format!("{date}T{h:02}:{min:02}:{s:02}.{ms:03}")
                }
            }
            DataRef::DateTime(_) => return Err(reject("UNSUPPORTED_DURATION")),
            other => Data::from(other).to_string(),
        };
        if string
            && (text.trim_start().starts_with(['=', '+', '-', '@'])
                || text.starts_with(['\t', '\n', '\r']))
        {
            risky += 1;
            if o.safe {
                text.insert(0, '\'')
            }
        }
        width = width.max(c + 1);
        size += text.len();
        let height = rows.len().max(r + 1);
        if height > 1048576 || width > 16384 || height * width > CELLS || size > MAX as usize {
            return Err(limit());
        }
        rows.resize_with(height, Vec::new);
        let row = &mut rows[r];
        if row.len() <= c {
            row.resize(c + 1, String::new())
        }
        row[c] = text;
    }
    if width == 0 {
        return Err(json!({"code":"EMPTY_TABLE"}));
    }
    report["sheet"] = json!(name);
    report["records"] = json!(rows.len());
    report["formulaLike"] = json!(risky);
    report["escaped"] = json!(if o.safe { risky } else { 0 });
    report["losses"] = json!(["formatting", "cellTypes", "emptyVsNull"]);
    let mut writer = csv::Writer::from_writer(Vec::new());
    for mut row in rows {
        row.resize(width, String::new());
        writer.write_record(row).map_err(format_error)?;
    }
    writer.into_inner().map_err(format_error)
}
