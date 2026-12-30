//! What `open "name"` starts in full-screen Drive: a web address in the
//! default browser, a folder of the user, or an app from the Start menu.
//!
//! A name never becomes a command line. Apps come only from the Start menu's
//! own shortcuts (or the few in `launch.rs`), web addresses only as plain
//! http(s), and folders only from inside the user's home.
//!
//! OS-neutral: the tests pass the shortcuts in.

use std::path::{Path, PathBuf};

use crate::launch::launch_for;

/// Where "open my browser" goes: the default browser needs an address.
const BROWSER_START: &str = "https://www.google.com/";
const FOLDERS: [&str; 6] = ["Desktop", "Documents", "Downloads", "Music", "Pictures", "Videos"];

#[derive(Debug, Clone, PartialEq)]
pub struct Opening {
    pub program: PathBuf,
    pub args: Vec<String>,
    /// What was opened, for the brain and the user.
    pub shown: String,
    /// `observed.open`: app, folder or url.
    pub kind: &'static str,
}

fn web_address(name: &str) -> Option<&str> {
    let lower = name.to_ascii_lowercase();
    let rest = lower
        .strip_prefix("https://")
        .or_else(|| lower.strip_prefix("http://"))?;
    let plain = name
        .bytes()
        .all(|b| b.is_ascii_graphic() && !matches!(b, b'"' | b'<' | b'>' | b'^' | b'`' | b'\\'));
    (plain && !rest.is_empty() && !rest.starts_with('/')).then_some(name)
}

fn words(s: &str) -> Vec<String> {
    s.to_lowercase()
        .split(|c: char| !c.is_alphanumeric() && c != '+' && c != '#')
        .filter(|w| !w.is_empty())
        .map(String::from)
        .collect()
}

/// The shortcut `name` means: the same name, else the only one that has all
/// its words. Several: an error that lists them, never a guess.
fn shortcut<'a>(name: &str, shortcuts: &'a [PathBuf]) -> Result<Option<&'a PathBuf>, String> {
    let wanted = words(name);
    if wanted.is_empty() {
        return Ok(None);
    }
    let stem = |p: &Path| p.file_stem().unwrap_or_default().to_string_lossy().into_owned();
    if let Some(same) = shortcuts.iter().find(|p| words(&stem(p)) == wanted) {
        return Ok(Some(same));
    }
    let mut found: Vec<&PathBuf> = Vec::new();
    for p in shortcuts {
        let has = words(&stem(p));
        if wanted.iter().all(|w| has.contains(w))
            && !has.iter().any(|w| w.starts_with("uninstall"))
            && !found.iter().any(|f| stem(f) == stem(p))
        {
            found.push(p);
        }
    }
    match found.as_slice() {
        [] => Ok(None),
        [one] => Ok(Some(one)),
        many => {
            let names: Vec<String> = many.iter().take(6).map(|p| stem(p)).collect();
            Err(format!(
                "bad_command: several apps match {name:?}: {}",
                names.join(", ")
            ))
        }
    }
}

pub fn resolve(name: &str, windows_dir: &Path, home: Option<&Path>, shortcuts: &[PathBuf]) -> Result<Opening, String> {
    let name = name.trim();
    let explorer = windows_dir.join("explorer.exe");
    let web = |url: &str| Opening {
        program: windows_dir.join("System32").join("rundll32.exe"),
        args: vec!["url.dll,FileProtocolHandler".into(), url.to_string()],
        shown: url.to_string(),
        kind: "url",
    };
    if let Some(url) = web_address(name) {
        return Ok(web(url));
    }
    if name.contains("://") {
        return Err("bad_command: only http and https addresses can be opened".into());
    }
    // "Downloads", "Downloads folder", "~/Downloads"
    let folder = name.strip_prefix("~/").unwrap_or(name);
    let folder = folder.strip_suffix(" folder").unwrap_or(folder);
    if let (Some(known), Some(home)) = (FOLDERS.iter().find(|f| f.eq_ignore_ascii_case(folder)), home) {
        // OneDrive may have moved it out of the home folder: then its own copy.
        let path = [home.join(known), home.join("OneDrive").join(known)]
            .into_iter()
            .find(|p| p.is_dir())
            .ok_or_else(|| format!("bad_command: there is no {known} folder"))?;
        return Ok(Opening {
            program: explorer,
            args: vec![path.to_string_lossy().into_owned()],
            shown: known.to_string(),
            kind: "folder",
        });
    }
    if name.contains(['/', '\\']) {
        return Err("bad_command: open takes an app, a web address or a folder such as Downloads".into());
    }
    let app = name.strip_suffix(" app").unwrap_or(name);
    let lower = app.to_lowercase();
    if matches!(
        lower.as_str(),
        "browser" | "web browser" | "my browser" | "the browser" | "default browser"
    ) {
        return Ok(web(BROWSER_START));
    }
    let own = match lower.as_str() {
        "calculator" => "CalculatorApp",
        "settings" | "windows settings" => "SystemSettings",
        "file explorer" | "files" => "explorer",
        other => other,
    };
    if let Some(l) = launch_for(own, windows_dir) {
        return Ok(Opening {
            program: l.program,
            args: l.args,
            shown: l.shown.to_string(),
            kind: "app",
        });
    }
    match shortcut(app, shortcuts)? {
        Some(link) => Ok(Opening {
            program: explorer,
            shown: link.file_stem().unwrap_or_default().to_string_lossy().into_owned(),
            args: vec![link.to_string_lossy().into_owned()],
            kind: "app",
        }),
        None => Err(format!(
            "open_not_found: no app named {name:?} in the Start menu; press the Windows key and search for it instead"
        )),
    }
}

/// Every shortcut in the Start menu: all users' and this user's.
pub fn start_menu_shortcuts() -> Vec<PathBuf> {
    let mut found = Vec::new();
    for var in ["ProgramData", "APPDATA"] {
        if let Some(base) = std::env::var_os(var) {
            let menu = Path::new(&base)
                .join("Microsoft")
                .join("Windows")
                .join("Start Menu")
                .join("Programs");
            collect(&menu, 0, &mut found);
        }
    }
    found
}

fn collect(dir: &Path, depth: usize, found: &mut Vec<PathBuf>) {
    let Ok(entries) = std::fs::read_dir(dir) else { return };
    for entry in entries.flatten() {
        let path = entry.path();
        if entry.file_type().is_ok_and(|t| t.is_dir()) {
            if depth < 4 {
                collect(&path, depth + 1, found);
            }
        } else if path.extension().is_some_and(|e| e.eq_ignore_ascii_case("lnk")) {
            found.push(path);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn open(name: &str) -> Result<Opening, String> {
        let links: Vec<PathBuf> = [
            "Google Chrome",
            "Microsoft Edge",
            "Visual Studio Code",
            "Visual Studio 2026",
            "Uninstall Zoom",
            "Zoom Workplace",
            "Notepad++",
        ]
        .iter()
        .map(|n| Path::new("menu").join(format!("{n}.lnk")))
        .collect();
        resolve(name, Path::new("win"), None, &links)
    }

    #[test]
    fn apps_are_found_by_their_everyday_name() {
        for (name, shown) in [
            ("Chrome", "Google Chrome"),
            ("google chrome", "Google Chrome"),
            ("edge app", "Microsoft Edge"),
            ("Visual Studio Code", "Visual Studio Code"),
            ("zoom", "Zoom Workplace"),
            ("Notepad++", "Notepad++"),
            ("Notepad", "Notepad"),
            ("Calculator", "Calculator"),
            ("Settings", "Settings"),
        ] {
            let o = open(name).unwrap();
            assert_eq!((o.shown.as_str(), o.kind), (shown, "app"), "{name}");
        }
        assert!(
            open("visual studio").unwrap_err().contains("several apps"),
            "never a guess"
        );
        assert!(open("no such app").unwrap_err().contains("Windows key"));
        assert!(open("").is_err());
    }

    #[test]
    fn web_addresses_are_http_only_and_never_a_command() {
        let o = open("https://example.com/a?b=c&d=e").unwrap();
        assert_eq!((o.kind, o.args[1].as_str()), ("url", "https://example.com/a?b=c&d=e"));
        assert_eq!(open("my browser").unwrap().kind, "url");
        for bad in [
            "file:///C:/x.exe",
            "ms-settings://x",
            "https://",
            "https:///x",
            "https://a b",
            "https://a\"b",
            r"C:\Windows\System32\cmd.exe",
            "../x",
            "~/../x",
        ] {
            assert!(open(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn known_folders_open_from_the_home_folder() {
        let home = std::env::temp_dir().join(format!("freefall-open-{}", std::process::id()));
        std::fs::create_dir_all(home.join("Downloads")).unwrap();
        for name in ["Downloads", "downloads folder", "~/Downloads"] {
            let o = resolve(name, Path::new("win"), Some(&home), &[]).unwrap();
            assert_eq!((o.shown.as_str(), o.kind), ("Downloads", "folder"), "{name}");
        }
        assert!(
            resolve("Music", Path::new("win"), Some(&home), &[]).is_err(),
            "not there"
        );
        std::fs::remove_dir_all(&home).unwrap();
    }
}
