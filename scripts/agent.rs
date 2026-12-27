use asheet::{Result, io_error};
use serde_json::{Value, json};
use std::{fs, io::Write, path::Path};

pub fn install(client: &str) -> Result<Value> {
    let root = match client {
        "codex" => ".agents",
        "claude" => ".claude",
        "opencode" => ".opencode",
        _ => return Err(super::usage()),
    };
    let mut dir = Path::new(".").to_owned();
    for part in [root, "skills", "asheet"] {
        dir.push(part);
        if let Err(e) = fs::create_dir(&dir)
            && e.kind() != std::io::ErrorKind::AlreadyExists
        {
            return Err(io_error(e));
        }
        if !fs::symlink_metadata(&dir).map_err(io_error)?.is_dir() {
            return Err(json!({"code":"INVALID_DIRECTORY","path":dir}));
        }
    }
    let path = dir.join("SKILL.md");
    let content = include_str!("skills/asheet/SKILL.md").replace("\r\n", "\n");
    let mut file = tempfile::NamedTempFile::new_in(&dir).map_err(io_error)?;
    file.write_all(content.as_bytes()).map_err(io_error)?;
    let status = match file.persist_noclobber(&path) {
        Ok(_) => "installed",
        Err(e) if e.error.kind() == std::io::ErrorKind::AlreadyExists => {
            if !fs::symlink_metadata(&path).map_err(io_error)?.is_file()
                || fs::read(&path).map_err(io_error)? != content.as_bytes()
            {
                return Err(json!({"code":"SKILL_CONFLICT","path":path}));
            }
            "unchanged"
        }
        Err(e) => return Err(io_error(e.error)),
    };
    Ok(json!({"client":client,"path":path,"status":status}))
}
