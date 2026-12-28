# FeatherTune Scene Edition

[下载最新刷机包](https://github.com/JaxsonWang/FeatherTune/releases/latest) · [查看构建记录](https://github.com/JaxsonWang/FeatherTune/actions/workflows/scene.yml)

本分支为 [FeatherTune](https://github.com/mingzun09/FeatherTune) 增加 Scene 外部调度入口，复用上游正式版的 ARM64 守护进程、内核模块和 WebUI，不增加常驻进程

## 启用

1. 关闭 Scene 内置 HP 和其他接管调频的模块，备份重要配置
2. 在模块管理器中刷入 `FeatherTune_v…-scene.…zip` 并重启，模块 ID 仍为 `feather_tune`，可覆盖上游版并沿用用户配置
3. 在 Scene 中确认外部调度显示为 FeatherTune Scene Edition 再启用调度，按需配置各应用，建议默认均衡

如果仍显示 HP，请保持调度关闭

自 v3.3.2-scene.2 起，模块启动的 WebUI 使用 `127.0.0.1:17891`，升级重启后请通过管理器 WebUI 或模块「操作」按钮重新打开，旧端口的书签不再适用

打包时统一设置服务启动环境变量 `FEATHER_HTTP_PORT`、操作按钮和 WebUI 地址，保留原版二进制。手动启动请用 `sh /data/adb/modules/feather_tune/bin/ctl.sh start`，直接运行原版二进制会绕过模块的端口设置

| Scene | FeatherTune 全局模式 |
| --- | --- |
| 省电 powersave | battery |
| 均衡 balance | auto |
| 性能 performance | perf |
| 极速 fast | perf |

`init` 和 `standby` 保留当前模式，息屏由 FeatherTune 管理

性能与极速共用上游最高性能档

适配层不写 CPU 节点，不修改温控、充电或应用名单

上游的应用专属规则优先于全局模式，希望由 Scene 控制的应用请在 WebUI 设为跟随场景

Scene 通过上游 `mode` 接口持久化全局模式，停止 Scene 后如需恢复自动模式，在 WebUI 选择自动

管理器里展示的是 Scene 版版本，WebUI 和 CLI 显示上游核心版本

## 检查和恢复

以下命令在设备 root shell 中执行

```sh
cat /data/powercfg.json
cat /data/adb/feather_scene/mode
sh /data/adb/modules/feather_tune/bin/ctl.sh status | grep -E '^(mode|profile|cfg_enable)='
```

`mode` 文件记录最近一次成功的 Scene 回调，首次切档前可能不存在

CLI 的 `mode` 是全局模式，`profile` 是实际策略

暂停、停止或超时不会记录成功

若管理器手动启动的进程随后台应用冻结，请重启手机，让模块通过开机服务启动

首次开机接入时将已有的 `/data/powercfg.sh` 和 `/data/powercfg.json` 备份到 `/data/adb/feather_scene/original`

升级保留首次备份，卸载时自动恢复

若外部文件被其他工具修改，跳过接管或恢复并保留备份，以免覆盖新配置

不会修改 Scene 的私有数据或自动切换 HP 开关

停用模块或换回上游版前，先关闭 Scene 调度，再执行以下命令恢复外部配置，随后停用或覆盖刷入并重启

```sh
sh /data/adb/modules/feather_tune/scene/manage.sh uninstall
```

单独停用模块不会运行卸载脚本

完全卸载会按上游逻辑清除 `/data/adb/feather`，如需保留 FeatherTune 配置请先备份

## 构建与同步

仅维护 `extensions/scene/` 和 `.github/workflows/scene.yml`

每日 UTC 02:27、14:27 检查最新上游正式版，也可手动触发

先在只读任务中合并、校验发布包摘要、文件清单、源码与二进制、运行兼容测试，再由独立任务复核提交树并推送和发布

出现冲突、上游开始使用扩展或工作流路径、校验失败时停止同步

同一上游版本发布扩展更新时，递增 `revision`（1–999），已发布的版本不会覆盖

Scene 版 versionCode 为上游值 × 1000 加修订号，在线更新指向本 Fork 最新 Release 的 `update.json`

返回原版需要手动覆盖刷入

在与上游正式标签一致的工作树中执行，需 Python 3.10+、GitHub CLI 和 jq

```sh
tag=$(sed -n 's/^version=//p' module/module.prop)
asset="FeatherTune_$tag.zip"
repo=mingzun09/FeatherTune
gh release download "$tag" -R "$repo" -p "$asset" -D dist/upstream
digest=$(gh api "repos/$repo/releases/tags/$tag" --jq ".assets[] | select(.name==\"$asset\") | .digest")
python3 extensions/scene/package.py "dist/upstream/$asset" --sha256 "${digest#sha256:}"
python3 tests/test_packaging.py
python3 extensions/scene/test_scene.py
# Linux，需 rustc
python3 extensions/scene/test_daemon.py
```

成品在 `dist/scene/`，源码见对应发布标签，Rust 和内核模块编译见[上游构建文档](../../docs/BUILD.md)
