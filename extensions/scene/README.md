# FeatherTune

[下载最新刷机包](https://github.com/JaxsonWang/FeatherTune/releases/latest) · [查看构建记录](https://github.com/JaxsonWang/FeatherTune/actions/workflows/scene.yml)

本分支为 [FeatherTune](https://github.com/mingzun09/FeatherTune) 增加 Scene 外部调度入口，复用上游调度策略、内核模块和 WebUI，不增加常驻进程

## 启用

1. 关闭 Scene 内置 HP 和其他接管调频的模块，备份重要配置
2. 在模块管理器中刷入 `FeatherTune_v…-scene.…zip` 并重启，模块 ID 仍为 `feather_tune`，可覆盖上游版并沿用用户配置
3. 在 Scene 中确认外部调度显示为 FeatherTune 再启用调度，按需配置各应用，建议默认均衡

如果仍显示 HP，请保持调度关闭

自 v3.3.2-scene.2 起，模块启动的 WebUI 使用 `127.0.0.1:17891`，升级重启后请通过管理器 WebUI 或模块「操作」按钮重新打开，旧端口的书签不再适用

打包时统一设置服务启动环境变量 `FEATHER_HTTP_PORT`、操作按钮和 WebUI 地址

手动启动请用 `sh /data/adb/modules/feather_tune/bin/ctl.sh start`，直接运行二进制会绕过模块的端口设置

| Scene | FeatherTune 全局模式 |
| --- | --- |
| 省电 powersave | battery |
| 均衡 balance | auto |
| 性能 performance | performance |
| 极速 fast | perf |

切档只在守护进程内存中生效，`config.ini` 里的模式是恢复基准，重复回调不会重新应用同一档位

收到 `init`、`standby`、`stop`、`exit`、`reset` 或 `disable` 时释放临时模式

调度关闭或 `scene-daemon` 退出但没有发出回调时，借用上游周期检查识别开关和进程变化，不另起轮询服务

在 WebUI 手动切档会结束当前临时模式，新模式将作为下一次恢复基准

仅修改强度等其他设置时保留临时模式，暂停调度后不会因 Scene 回调重新启用

旧版曾将 Scene 档位写入用户配置，升级时无法还原更早的选择

请在首次启用前确认 WebUI 中的默认模式

性能档空闲时的性能核、超大核上限分别为 88% 和 82%，按芯片可用频点向下取整，不随省电收紧强度滑块变化

触摸、应用启动加速或 ADPF 请求提频时，性能档放开到 100%，交互结束后恢复空闲上限

极速对应 WebUI 的「满速」，空闲时也不收紧上限，两档均服从系统温控

在 WebUI 首页、调度页或单应用策略中可直接选择「性能」

通过 WebUI 或 CLI 执行 `mode performance` 会持久化全局选择，Scene 回调仍为临时切档

适配层不写 CPU 节点，不修改温控、充电或应用名单

上游的应用专属规则优先于全局模式，希望由 Scene 控制的应用请在 WebUI 设为跟随场景

管理器里展示的是 Scene 版版本，WebUI 和 CLI 显示上游核心版本

## 检查和恢复

以下命令在设备 root shell 中执行

```sh
cat /data/powercfg.json
cat /dev/feather_scene/mode
sh /data/adb/modules/feather_tune/bin/ctl.sh status | grep -E '^(mode|profile|cfg_enable)='
```

`mode` 文件位于内存文件系统，仅在接管期间存在，重启或结束接管后清除

从 v3.3.2-scene.5 起，`/dev/feather_scene` 目录权限为 `0700`，档位文件及写入时的临时文件权限为 `0600`，仅供 root 进程访问

CLI 的 `mode` 是全局模式，`profile` 是实际策略

如需手动结束临时模式，可执行 `sh /data/adb/modules/feather_tune/bin/ctl.sh scene release`

模块监督进程启动时检查继承的 cgroup v2，若位于管理器的应用进程组，则仅将监督进程自身移到根组，后续子进程继承该分组

需要系统允许 root 写入 `/sys/fs/cgroup/cgroup.procs`，失败时请查看 `feather.log` 并重启设备

首次开机接入时将已有的 `/data/powercfg.sh` 和 `/data/powercfg.json` 备份到 `/data/adb/feather_scene/original`

升级保留首次备份

安装或卸载中断时保留待完成的快照，下次运行会校验两个文件并重试，卸载仅在原配置恢复并核对成功后清理备份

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

先用上游正式包校验工作树，再在临时目录应用 `performance.patch`，接入配置与命令扩展，编译带内存切档接口的 ARM64 静态守护进程，重新生成构建摘要

上游源码和仓库中的预编译文件不变，ZIP 内的 `bin/feather` 与上游不同，`cvchg.ko` 保持原样

每日 UTC 02:27、14:27 检查最新上游正式版，也可手动触发

先在只读任务中合并、校验发布包摘要、文件清单、源码与二进制、运行兼容测试，再由独立任务复核提交树并推送和发布

出现冲突、上游开始使用扩展或工作流路径、校验失败时停止同步

同一上游版本发布扩展更新时，递增 `revision`（1–999），已发布的版本不会覆盖

Scene 版 versionCode 为上游值 × 1000 加修订号，在线更新指向本 Fork 最新 Release 的 `update.json`

返回原版需要手动覆盖刷入

在与上游正式标签一致的工作树中执行，需 Python 3.10+、Git、GitHub CLI、Rust、Cargo、`aarch64-unknown-linux-gnu` 标准库及 `aarch64-linux-gnu-gcc` 和目标静态 libc

```sh
tag=$(sed -n 's/^version=//p' module/module.prop)
asset="FeatherTune_$tag.zip"
repo=mingzun09/FeatherTune
gh release download "$tag" -R "$repo" -p "$asset" -D dist/upstream
digest=$(gh api "repos/$repo/releases/tags/$tag" --jq ".assets[] | select(.name==\"$asset\") | .digest")
python3 extensions/scene/package.py "dist/upstream/$asset" --sha256 "${digest#sha256:}"
python3 tests/test_packaging.py
python3 extensions/scene/test_scene.py
# Linux ARM64 直接运行 ZIP 中的二进制，其他 Linux 架构在临时目录编译同一套源文件
python3 extensions/scene/test_daemon.py
```

成品在 `dist/scene/`，源码见对应发布标签，Rust 和内核模块编译见[上游构建文档](../../docs/BUILD.md)
