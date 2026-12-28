"""在上游正式版 ZIP 上叠加 Scene 文件，保留原始二进制和上游构建校验"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import stat
import sys
import tempfile
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
import build
from tools import build_info

PROJECT = "https://github.com/JaxsonWang/FeatherTune"
OUTPUT = ROOT / "dist/scene"
HTTP_PORT = 17891


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def verify_base(archive, version, code):
    build.check_version_sync(str(ROOT), version, code)
    files = dict(build.collect())
    files.pop("etc/build-info.json", None)
    expected = set(files) | {"etc/build-info.json"}
    require(sorted(archive.namelist()) == sorted(expected), "上游包文件清单与源码不一致")
    for name, path in files.items():
        data = archive.read(name)
        require(data == build.load(name, path)[0], f"上游包与源码不一致 {name}")
        build.validate(name, data)
    with tempfile.TemporaryDirectory() as directory:
        info = Path(directory) / "build-info.json"
        info.write_bytes(archive.read("etc/build-info.json"))
        original = build_info.INFO
        try:
            build_info.INFO = info
            build_info.verify()
        finally:
            build_info.INFO = original
    cfg = (ROOT / "rust/cfg.rs").read_text()
    modes = re.search(r'\("mode", Kind::Enum\(&\[([^]]+)\]', cfg)
    require(modes and all(f'"{m}"' in modes[1] for m in ("auto", "battery", "perf")),
            "上游模式接口已变化")
    cmd = (ROOT / "rust/cmd.rs").read_text()
    for token in ('"mode" =>', '"cfg_enable"', '"profile"', '"applied='):
        require(token in cmd, f"上游 CLI 接口已变化 {token}")
    require('"_lock" =>' in (ROOT / "rust/main.rs").read_text(), "上游缺少 _lock 接口")
    require('var("FEATHER_HTTP_PORT")' in (ROOT / "rust/state.rs").read_text(),
            "上游 HTTP 端口配置接口已变化")


def webui_overlay(archive):
    # 开机、操作按钮和 WebUI 重启都经 service.sh，客户端也必须指向相同端口
    origin = f"http://127.0.0.1:{HTTP_PORT}"
    changes = {
        "service.sh": ('export FEATHER_DATA=', f'export FEATHER_HTTP_PORT={HTTP_PORT}\nexport FEATHER_DATA=', 1),
        "action.sh": ("PORT=${FEATHER_HTTP_PORT:-7891}", f"PORT={HTTP_PORT}", 1),
        "webroot/app.js": ("http://127.0.0.1:7891", origin, 1),
        "webroot/index.html": ("http://127.0.0.1:7891/", origin + "/", 2),
    }
    patched = {}
    for filename, (before, after, count) in changes.items():
        source = archive.read(filename).decode()
        require(source.count(before) == count, f"上游 WebUI 端口入口已变化 {filename}")
        patched[filename] = source.replace(before, after).encode()
    return patched


def overlay(archive, version, code):
    props = archive.read("module.prop").decode()
    require("id=feather_tune\n" in props, "模块 ID 已变化")
    for key, value in {
        "name": "羽量调校 · FeatherTune Scene Edition",
        "version": version,
        "versionCode": code,
        "updateJson": PROJECT + "/releases/latest/download/update.json",
    }.items():
        props, count = re.subn(rf"^{key}=.*$", f"{key}={value}", props, flags=re.M)
        require(count == 1, f"模块属性异常 {key}")

    result = {"module.prop": props.encode()}
    result.update(webui_overlay(archive))
    for filename, action in (("post-fs-data.sh", "install"), ("uninstall.sh", "uninstall")):
        script = archive.read(filename).decode()
        require(script.endswith("\nexit 0\n") and 'MODDIR=' in script, f"上游入口已变化 {filename}")
        hook = f'sh "$MODDIR/scene/manage.sh" {action} || echo "FeatherTune Scene: {action} failed" >&2\n'
        result[filename] = (script.removesuffix("exit 0\n") + hook + "exit 0\n").encode()
    custom = archive.read("customize.sh")
    require(b"\nexit " not in custom and b"\nreturn " not in custom, "上游安装入口已变化")
    result["customize.sh"] = custom + (
        f'\nui_print "- Scene Edition {version} · 重启后在 Scene 选择外部调度，停用内置 HP"\n'
    ).encode()
    manifest = json.loads((HERE / "powercfg.json").read_text())
    manifest.update(version=version, versionCode=code)
    result["scene/powercfg.json"] = (json.dumps(manifest, indent=4) + "\n").encode()
    for name in ("powercfg.sh", "manage.sh"):
        result["scene/" + name] = (HERE / name).read_bytes()
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    require(hashlib.sha256(args.archive.read_bytes()).hexdigest() == args.sha256,
            "上游发布包 SHA-256 不匹配")
    upstream, base_code = build.version()
    revision = int((HERE / "revision").read_text())
    require(1 <= revision <= 999, "Scene 修订号超出范围")
    version = f"{upstream}-scene.{revision}"
    code = int(base_code) * 1000 + revision
    require(0 < code < 2**31, "versionCode 超出范围")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    package = OUTPUT / f"FeatherTune_{version}.zip"
    with ZipFile(args.archive) as archive:
        verify_base(archive, upstream, base_code)
        changed = overlay(archive, version, code)
        require(not any(name.startswith("scene/") for name in archive.namelist()), "上游已包含 scene 目录")
        with ZipFile(package, "w", ZIP_DEFLATED, compresslevel=9) as out:
            for entry in archive.infolist():
                data = changed.pop(entry.filename, archive.read(entry))
                out.writestr(entry, data)
            for name, data in changed.items():
                entry = ZipInfo(name, archive.getinfo("module.prop").date_time)
                entry.create_system = 3
                entry.external_attr = (stat.S_IFREG | (0o755 if name.endswith(".sh") else 0o644)) << 16
                out.writestr(entry, data, compress_type=ZIP_DEFLATED)
    with ZipFile(package) as result:
        require(result.testzip() is None, "Scene ZIP 校验失败")
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    (OUTPUT / (package.name + ".sha256")).write_text(f"{digest}  {package.name}\n")
    release = f"{PROJECT}/releases/download/{version}"
    update = dict(version=version, versionCode=code, zipUrl=f"{release}/{package.name}",
                  changelog=f"{release}/changelog.md")
    (OUTPUT / "update.json").write_text(json.dumps(update, indent=2) + "\n")
    (OUTPUT / "changelog.md").write_text(
        f"# FeatherTune Scene Edition {version}\n\n"
        f"基于 [FeatherTune {upstream}](https://github.com/mingzun09/FeatherTune/releases/tag/{upstream})，"
        "保留原模块 ID、WebUI 和调度核心\n\n"
        f"WebUI 使用本机端口 {HTTP_PORT}，避免与 Surfing 的 7891 冲突，升级重启后请从模块入口重新打开\n\n"
        "覆盖安装前请关闭 Scene 内置 HP，重启后选择 FeatherTune 外部调度\n\n"
        "省电对应 battery，均衡对应 auto，性能和极速共用 perf\n\n"
        f"[使用说明和卸载恢复]({PROJECT}/blob/{version}/extensions/scene/README.md)\n\n"
        f"上游 ZIP SHA-256 `{args.sha256}`\n\nScene ZIP SHA-256 `{digest}`\n")
    print(package, digest)


if __name__ == "__main__":
    main()
