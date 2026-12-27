use asheet::{Result, io_error};
use serde_json::{Value, json};
use std::{fs, io::Write, path::Path};

pub fn install(skills_dir: &str) -> Result<Value> {
    use std::path::Component;
    let root = Path::new(skills_dir);
    if !root
        .components()
        .any(|part| matches!(part, Component::Normal(_)))
        || root
            .components()
            .any(|part| !matches!(part, Component::Normal(_) | Component::CurDir))
    {
        return Err(json!({"code":"INVALID_DIRECTORY","path":root}));
    }
    let mut dir = Path::new(".").to_owned();
    for part in root.join("asheet").components() {
        if part == Component::CurDir {
            continue;
        }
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
    Ok(json!({"path":path,"status":status}))
}
