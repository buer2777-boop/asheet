use asheet::{Access, Result, Session, Store, import_csv, io_error, load};
use serde_json::{Value, json};
use std::{
    env,
    io::{BufRead, Read, Write},
    path::{Path, PathBuf},
};
#[path = "../scripts/agent.rs"]
mod agent;
#[path = "../scripts/convert.rs"]
mod convert;

fn usage() -> Value {
    json!({"code":"USAGE","reason":"agent install [--skills-dir PROJECT_RELATIVE_PATH] | convert INPUT OUTPUT [--sheet NAME] [--key FIELD | --schema PATH] [--results] [--safe] | convert --json | validate FILE | calculate FILE | save-as FILE DEST | describe FILE_OR_BOOK | request [FILE] | session [FILE] | import FILE --book ID | preview-import FILE --book ID --revision N | import-csv FILE --schema JSON_FILE --book ID | export ID DEST [--revision N] [--csv] [--results] [--safe] | version --json"})
}
fn serve(mut request: impl FnMut(&Value) -> Result<Value>) -> Result<()> {
    const MAX: usize = 1 << 20;
    let mut input = std::io::stdin().lock();
    let mut output = std::io::stdout().lock();
    let mut line = Vec::new();
    loop {
        line.clear();
        let n = input
            .by_ref()
            .take((MAX + 2) as u64)
            .read_until(b'\n', &mut line)
            .map_err(io_error)?;
        if n == 0 {
            return Ok(());
        }
        if line.last() == Some(&b'\n') {
            line.pop();
            if line.last() == Some(&b'\r') {
                line.pop();
            }
        } else if n == MAX + 2 {
            input.skip_until(b'\n').map_err(io_error)?;
        }
        let result = read_json(line.as_slice()).and_then(|v| request(&v));
        let reply = match result {
            Ok(v) => json!({"ok":true,"result":v}),
            Err(e) => json!({"ok":false,"error":e}),
        };
        writeln!(output, "{reply}")
            .and_then(|_| output.flush())
            .map_err(io_error)?;
    }
}
fn dispatch() -> Result<()> {
    let args: Vec<_> = env::args_os().skip(1).collect();
    if args.first().is_some_and(|arg| arg == "session") {
        return match &args[1..] {
            [file] => {
                let session = Session::new(load(Path::new(file))?, Access::FULL)?;
                serve(|q| session.request(q))
            }
            [] => {
                let mut store = managed(false)?.0;
                serve(|q| store.request(q))
            }
            _ => Err(usage()),
        };
    }
    println!("{}", run()?);
    Ok(())
}
fn read_json(input: impl Read) -> Result<Value> {
    let mut bytes = Vec::new();
    input
        .take(1048577)
        .read_to_end(&mut bytes)
        .map_err(io_error)?;
    if bytes.len() > 1048576 {
        return Err(json!({"code":"LIMIT_EXCEEDED"}));
    }
    serde_json::from_slice(bytes.strip_prefix(&[239, 187, 191]).unwrap_or(&bytes))
        .map_err(|e| json!({"code":"INVALID_REQUEST","reason":e.to_string()}))
}
fn managed(create: bool) -> Result<(Store, PathBuf)> {
    let dir = if let Some(path) = env::var_os("ASHEET_HOME") {
        PathBuf::from(path)
    } else {
        PathBuf::from(
            env::var_os("LOCALAPPDATA")
                .or_else(|| env::var_os("HOME"))
                .ok_or_else(usage)?,
        )
        .join("ASheet")
    };
    let path = dir.join("books.sqlite3");
    if create {
        std::fs::create_dir_all(&dir).map_err(io_error)?
    } else if !path.is_file() {
        return Err(json!({"code":"NOT_FOUND"}));
    }
    let actor = env::var("USERNAME")
        .or_else(|_| env::var("USER"))
        .unwrap_or_else(|_| "local".into());
    Ok((Store::open(&path, &actor, Access::FULL)?, path))
}
fn run() -> Result<Value> {
    let args: Vec<String> = env::args_os()
        .skip(1)
        .map(|v| v.into_string().map_err(|_| usage()))
        .collect::<Result<_>>()?;
    let args = args.iter().map(String::as_str).collect::<Vec<_>>();
    match args.as_slice() {
        ["agent", "install"] => agent::install(".agents/skills"),
        ["agent", "install", "--skills-dir", dir] => agent::install(dir),
        ["convert", args @ ..] => convert::run(args),
        ["version", "--json"] => Ok(
            json!({"version":env!("CARGO_PKG_VERSION"),"cli":["convert-v1","agent-install-v2"],"protocol":"m3-v1","capabilities":["receipt","head"],"fileProtocol":"m2-v1","formats":["0.2"],"calculations":["decimal-v1"],"sqlite":rusqlite::version()}),
        ),
        ["request"] => {
            let req = read_json(std::io::stdin())?;
            managed(false)?.0.request(&req)
        }
        ["describe", id] if !Path::new(id).is_file() && !id.ends_with(".asheet") => managed(false)?
            .0
            .request(&json!({"op":"describe","book":id})),
        [op @ ("describe" | "request"), file] => {
            let req = if *op == "describe" {
                json!({"op":"describe"})
            } else {
                read_json(std::io::stdin())?
            };
            Session::new(load(Path::new(file))?, Access::FULL)?.request(&req)
        }
        ["validate", file] => {
            let b = load(Path::new(file))?;
            Ok(json!({"sheet":b.sheet(),"valid":true,"records":b.row_count()}))
        }
        ["calculate", file] => load(Path::new(file))?.calculate(),
        ["save-as", file, dest] => {
            let b = load(Path::new(file))?;
            b.save_as(Path::new(dest))?;
            Ok(json!({"saved":true,"sheet":b.sheet(),"records":b.row_count()}))
        }
        ["import", file, "--book", id] | ["import-csv", file, "--schema", _, "--book", id] => {
            let b = if args[0] == "import" {
                load(Path::new(file))?
            } else {
                let schema = read_json(std::fs::File::open(args[3]).map_err(io_error)?)?;
                let mut bytes = vec![];
                std::fs::File::open(file)
                    .map_err(io_error)?
                    .take(32 * 1024 * 1024 + 1)
                    .read_to_end(&mut bytes)
                    .map_err(io_error)?;
                import_csv(&bytes, &schema)?
            };
            let (mut store, path) = managed(true)?;
            let mut out = store.import(id, &b)?;
            out["storage"] = json!(path);
            Ok(out)
        }
        ["preview-import", file, "--book", id, "--revision", n] => managed(false)?
            .0
            .preview_import(id, n.parse().map_err(|_| usage())?, &load(Path::new(file))?),
        ["export", id, dest, options @ ..] => {
            let mut rev = None;
            let mut csv = false;
            let mut results = false;
            let mut safe = false;
            let mut it = options.iter();
            while let Some(option) = it.next() {
                match *option {
                    "--revision" if rev.is_none() => {
                        rev = Some(
                            it.next()
                                .ok_or_else(usage)?
                                .parse::<i64>()
                                .map_err(|_| usage())?,
                        )
                    }
                    "--csv" => csv = true,
                    "--results" => results = true,
                    "--safe" => safe = true,
                    _ => return Err(usage()),
                }
            }
            if !csv && (safe || results) {
                return Err(usage());
            }
            managed(false)?
                .0
                .export(id, rev, Path::new(dest), csv.then_some((results, safe)))
        }
        _ => Err(usage()),
    }
}
fn main() -> std::process::ExitCode {
    match dispatch() {
        Ok(()) => std::process::ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("{e}");
            std::process::ExitCode::FAILURE
        }
    }
}
