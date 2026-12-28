// 上游配置解析和持久化逻辑原样保留，Scene 只在主控制线程持有临时档位
mod upstream;
pub use upstream::*;

use crate::state::st;
use crate::util::{geteuid, mtime};
use std::cell::RefCell;
use std::fs;
use std::io::{self, Write};
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt, PermissionsExt};
use std::os::unix::io::AsRawFd;
use std::path::PathBuf;
use std::time::{Duration, Instant};

struct Session {
    base: String,
    mode: &'static str,
    action: String,
    pid: u32,
    started: u64,
    prefs: String,
    prefs_time: (i64, i64),
    checked: Instant,
}

thread_local! {
    static SESSION: RefCell<Option<Session>> = const { RefCell::new(None) };
}

// 管理器可能以 umask 0000 启动服务。只收紧 Scene 的目录和文件，不改变进程级 umask
fn update_mode_file(action: Option<&str>) -> io::Result<()> {
    let path = PathBuf::from(&st().p.dev).join("feather_scene");
    if action.is_some() {
        fs::DirBuilder::new().recursive(true).mode(0o700).create(&path)?;
    }
    let meta = fs::symlink_metadata(&path)?;
    if !meta.is_dir() || meta.uid() != unsafe { geteuid() } {
        return Err(io::ErrorKind::PermissionDenied.into());
    }
    // 通过已校验的目录句柄操作，避免跟随被替换的路径
    let dir = fs::File::open(&path)?;
    let opened = dir.metadata()?;
    if (opened.dev(), opened.ino()) != (meta.dev(), meta.ino()) {
        return Err(io::ErrorKind::PermissionDenied.into());
    }
    if opened.mode() & 0o7777 != 0o700 {
        dir.set_permissions(fs::Permissions::from_mode(0o700))?;
    }
    let root = PathBuf::from(format!("/proc/self/fd/{}", dir.as_raw_fd()));
    let mode = root.join("mode");
    let temp = root.join("mode.new");
    let _ = fs::remove_file(&temp);
    let Some(action) = action else {
        return fs::remove_file(mode);
    };
    let mut file = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&temp)?;
    let result = writeln!(file, "{action}").and_then(|_| fs::rename(&temp, mode));
    if result.is_err() {
        let _ = fs::remove_file(temp);
    }
    result
}

// 进程名和启动时刻一起判断，避免 PID 被复用后错误保留旧档位
fn start_time(pid: u32) -> Option<u64> {
    let stat = fs::read_to_string(format!("{}/{pid}/stat", st().p.proc_)).ok()?;
    let fields = stat.strip_prefix(&format!("{pid} (scene-daemon) "))?;
    let mut fields = fields.split_whitespace();
    if matches!(fields.next()?, "Z" | "X") {
        return None;
    }
    fields.nth(18)?.parse().ok()
}

fn disabled(prefs: &str) -> bool {
    // 只识别明确的关闭信号，其他 Scene 版本可能没有这个字段
    fs::read_to_string(prefs).is_ok_and(|xml| {
        xml.split('<').any(|element| {
            let tag = element.split('>').next().unwrap_or_default();
            tag.contains("name=\"dynamic_control\"") && tag.contains("value=\"false\"")
        })
    })
}

impl Session {
    fn alive(&mut self) -> bool {
        if self.checked.elapsed() < Duration::from_secs(1) {
            return true;
        }
        self.checked = Instant::now();
        if start_time(self.pid) != Some(self.started) {
            return false;
        }
        let updated = mtime(&self.prefs);
        if updated != self.prefs_time {
            self.prefs_time = updated;
            return !disabled(&self.prefs);
        }
        true
    }
}

pub fn release_scene() -> bool {
    if let Some(session) = SESSION.take() {
        st().c.mode = session.base;
        st().rt.cfg_changed = true;
        let _ = update_mode_file(None);
        return true;
    }
    false
}

// 使用原有配置检查节拍处理退出，不增加轮询线程或唤醒
pub fn cfg_load() -> bool {
    let initial = st().conf_mtime.is_none();
    let changed = upstream::cfg_load();
    if !st().daemon {
        return changed;
    }
    if initial {
        let _ = update_mode_file(None);
    }
    let end = SESSION.with_borrow_mut(|slot| {
        let Some(session) = slot else { return false };
        if changed {
            let manual = st().c.mode != session.base;
            session.base = st().c.mode.clone();
            if manual || st().c.enable == 0 {
                return true;
            }
            st().c.mode = session.mode.into();
        }
        !session.alive()
    });
    if end {
        release_scene();
    }
    changed || end
}

pub fn cfg_set(key: &str, value: &str) -> Result<(), &'static str> {
    upstream::cfg_set(key, value)?;
    // 上游每次持久化后都会重读整个配置，其他设置不应打断 Scene
    if key == "mode" || st().c.enable == 0 {
        let saved = st().c.mode.clone();
        release_scene();
        st().c.mode = saved;
    } else {
        SESSION.with_borrow(|slot| {
            if let Some(session) = slot {
                st().c.mode = session.mode.into();
            }
        });
    }
    Ok(())
}

pub fn scene_mode(action: &str, pid: u32) -> Result<bool, &'static str> {
    let mode = match action {
        "powersave" => "battery",
        "balance" => "auto",
        "performance" => "performance",
        "fast" => "perf",
        _ => return Err("bad_action"),
    };
    let started = start_time(pid).ok_or("scene_stopped")?;
    let prefs = std::env::var("FEATHER_SCENE_PREFS")
        .unwrap_or_else(|_| "/data/data/com.omarea.vtools/shared_prefs/global.xml".into());
    let prefs_time = mtime(&prefs);
    if disabled(&prefs) {
        return Err("scene_disabled");
    }
    SESSION.with_borrow_mut(|slot| {
        if slot
            .as_ref()
            .is_some_and(|s| s.pid == pid && s.started == started && s.action == action)
        {
            return Ok(false);
        }
        let base = slot
            .as_ref()
            .map_or_else(|| st().c.mode.clone(), |s| s.base.clone());
        update_mode_file(Some(action)).map_err(|_| "scene_state")?;
        let changed = st().c.mode != mode;
        *slot = Some(Session {
            base,
            mode,
            action: action.into(),
            pid,
            started,
            prefs,
            prefs_time,
            checked: Instant::now(),
        });
        st().c.mode = mode.into();
        Ok(changed)
    })
}
