// 仅在线控制通道接受 Scene 请求，离线 CLI 无法把临时档位写入 config.ini
mod upstream;
pub use upstream::*;

use crate::{adpf, cfg, corealloc, policy, state::st};
use std::time::Instant;

pub fn run_cmd_with_pkgs(line: &str, packages: Option<&[String]>) -> String {
    let mut args = line.split_whitespace();
    match args.next() {
        Some("scene") => {}
        Some("restore-sched") => {
            cfg::release_scene();
            return upstream::run_cmd_with_pkgs(line, packages);
        }
        _ => return upstream::run_cmd_with_pkgs(line, packages),
    }
    if !st().daemon || crate::stop_marked() {
        return "err=daemon_down\n".into();
    }
    let refreshed = cfg::cfg_load();
    let action = args.next().unwrap_or_default();
    let changed = if action == "release" {
        cfg::release_scene()
    } else {
        if st().c.enable == 0 || st().rt.sched_paused {
            return "err=scheduling_paused\n".into();
        }
        let Some(pid) = args.next().and_then(|s| s.parse::<u32>().ok()) else {
            return "err=bad_pid\n".into();
        };
        match cfg::scene_mode(action, pid) {
            Ok(changed) => changed,
            Err(err) => return format!("err={err}\n"),
        }
    };
    if changed || refreshed {
        let now = Instant::now();
        st().rt.cfg_changed = true;
        policy::evaluate(now, true);
        adpf::tick(now);
        corealloc::tick(now);
        // status 已经能读到实时结果，磁盘快照沿用上游周期，合并短时间内的多次切换
    }
    format!(
        "scene={} mode={} profile={}\n",
        action,
        st().c.mode,
        st().rt.cur
    )
}

pub fn write_stopped_state(profile: &str) {
    cfg::release_scene();
    upstream::write_stopped_state(profile);
}
