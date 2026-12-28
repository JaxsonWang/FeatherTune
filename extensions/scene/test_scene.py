"""从成品 ZIP 取脚本，在临时目录模拟 Scene 回调和安装生命周期"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "dist/scene"
UPDATE = json.loads((OUT / "update.json").read_text())
ZIP = OUT / UPDATE["zipUrl"].split("/")[-1]


class SceneTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.mod = self.root / "adb/modules/feather_tune"
        self.state = self.root / "adb/feather_scene"
        self.data = self.root / "adb/feather"
        self.data.mkdir(parents=True)
        self.scene = self.mod / "scene"
        self.scene.mkdir(parents=True)
        self.bin = self.mod / "bin"
        self.bin.mkdir()
        with ZipFile(ZIP) as archive:
            for name in ("powercfg.sh", "manage.sh", "powercfg.json"):
                source = archive.read("scene/" + name).decode()
                (self.scene / name).write_text(source.replace("/data", str(self.root)))
        self.env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}")
        if not shutil.which("timeout"):
            self.script("timeout", 'shift\nexec "$@"')
        self.script("feather", '[ "$1" = _lock ] || exit 1\nshift 2\nexec "$@"')
        self.script("ctl.sh", """
case "$1" in
    status)
        echo "mode=$(cat "$FEATHER_DATA/current")"
        echo "profile=${PROFILE:-daily}"
        echo "cfg_enable=${ENABLED:-1}"
        ;;
    mode)
        echo "$2" >> "$FEATHER_DATA/calls"
        case ${REPLY:-ok} in
            failed) exit 1 ;;
            down) echo 'ok=saved daemon=down' ;;
            ok) echo "$2" > "$FEATHER_DATA/current"; echo "applied=$2 perf=100 prime=100" ;;
        esac
        ;;
esac
""")
        (self.data / "current").write_text("auto\n")

    def script(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    def invoke(self, action, success=True, **env):
        script = self.scene / "manage.sh" if action in ("install", "uninstall") else self.root / "powercfg.sh"
        result = subprocess.run(["sh", str(script), action, "com.example.app"],
                                env={**self.env, **env}, text=True, capture_output=True, timeout=8)
        self.assertEqual(result.returncode == 0, success, (action, result.stderr))

    def test_package(self):
        digest = hashlib.sha256(ZIP.read_bytes()).hexdigest()
        self.assertEqual(Path(str(ZIP) + ".sha256").read_text(), f"{digest}  {ZIP.name}\n")
        with ZipFile(ZIP) as archive:
            manifest = json.loads(archive.read("scene/powercfg.json"))
            props = dict(line.split("=", 1) for line in archive.read("module.prop").decode().splitlines() if "=" in line)
            self.assertEqual(props["id"], "feather_tune")
            self.assertEqual(manifest["module"], props["id"])
            self.assertEqual(manifest["entry"], "/data/powercfg.sh")
            self.assertEqual(props["updateJson"], "https://github.com/JaxsonWang/FeatherTune/releases/latest/download/update.json")
            for key in ("version", "versionCode"):
                self.assertEqual(UPDATE[key], manifest[key])
                self.assertEqual(str(UPDATE[key]), props[key])
            self.assertTrue(UPDATE["zipUrl"].endswith(f"/{props['version']}/{ZIP.name}"))
            for item in archive.infolist():
                name = item.filename
                if name.endswith(".sh") or name == "bin/feather":
                    self.assertEqual(item.external_attr >> 16 & 0o777, 0o755, name)
                if name.endswith(".sh"):
                    subprocess.run(["sh", "-n"], input=archive.read(name), check=True)
                if name not in ("module.prop", "customize.sh", "post-fs-data.sh", "uninstall.sh",
                                "service.sh", "action.sh", "webroot/app.js", "webroot/index.html",
                                "etc/build-info.json") and not name.startswith("scene/"):
                    self.assertEqual(archive.read(name), (ROOT / "module" / name).read_bytes(), name)
            for name, action in (("post-fs-data.sh", "install"), ("uninstall.sh", "uninstall")):
                self.assertIn(f'sh "$MODDIR/scene/manage.sh" {action} ', archive.read(name).decode())

    def test_webui_only_changes_port(self):
        edits = {
            "service.sh": (b"export FEATHER_HTTP_PORT=17891\n", b""),
            "action.sh": (b"\nPORT=17891\n", b"\nPORT=${FEATHER_HTTP_PORT:-7891}\n"),
            "webroot/app.js": (b"127.0.0.1:17891", b"127.0.0.1:7891"),
            "webroot/index.html": (b"127.0.0.1:17891", b"127.0.0.1:7891"),
        }
        with ZipFile(ZIP) as archive:
            for name, (new, old) in edits.items():
                data = archive.read(name)
                self.assertIn(new, data, name)
                self.assertNotIn(b":7891", data, name)
                self.assertEqual(data.replace(new, old), (ROOT / "module" / name).read_bytes(), name)

    def test_callbacks_and_webui_override(self):
        self.invoke("install")
        for action in ("init", "standby", "balance", "powersave", "performance", "fast", "balance"):
            self.invoke(action)
        self.assertEqual((self.data / "calls").read_text().splitlines(), ["battery", "perf", "auto"])
        (self.data / "current").write_text("perf\n")
        self.invoke("balance")
        self.assertEqual((self.data / "current").read_text(), "auto\n")
        self.invoke("unknown", False)
        self.assertEqual((self.state / "mode").read_text(), "balance\n")

    def test_stopped_or_paused(self):
        self.invoke("install")
        for profile in ("stopped", "off", "sched_off", "starting"):
            self.invoke("fast", False, PROFILE=profile)
        self.invoke("fast", False, ENABLED="0")
        for marker in (self.mod / "disable", self.mod / "remove", self.data / "stop"):
            marker.touch()
            self.invoke("fast", False)
            marker.unlink()
        self.assertFalse((self.data / "calls").exists())

    def test_cli_failure_does_not_report_switch(self):
        self.invoke("install")
        self.invoke("balance")
        for reply in ("failed", "down"):
            self.invoke("powersave", False, REPLY=reply)
        self.assertEqual((self.state / "mode").read_text(), "balance\n")

    def test_first_install_and_removal(self):
        self.invoke("install")
        self.invoke("install")
        self.invoke("uninstall")
        self.invoke("uninstall")
        self.assertFalse(self.state.exists())
        self.assertEqual(list(self.root.glob("powercfg.*")), [])

    def test_upgrade_preserves_original(self):
        script = self.root / "powercfg.sh"
        script.write_text("original")
        script.chmod(0o750)
        self.invoke("install")
        (self.scene / "powercfg.json").write_text("new")
        self.invoke("install")
        self.assertEqual((self.root / "powercfg.json").read_text(), "new")
        self.invoke("uninstall")
        self.assertEqual(script.read_text(), "original")
        self.assertEqual(script.stat().st_mode & 0o777, 0o750)
        self.assertFalse((self.root / "powercfg.json").exists())

    def test_third_party_takeover(self):
        target = self.root / "powercfg.json"
        target.write_text("original")
        self.invoke("install")
        target.write_text("new-owner")
        self.invoke("install", False)
        self.invoke("uninstall", False)
        self.assertEqual(target.read_text(), "new-owner")
        self.assertEqual((self.state / "original/powercfg.json").read_text(), "original")

    def test_refuse_symlink(self):
        target = self.root / "powercfg.json"
        target.symlink_to(self.data / "current")
        self.invoke("install", False)
        self.assertTrue(target.is_symlink())
        self.assertFalse((self.root / "powercfg.sh").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
