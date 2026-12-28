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
        self.script("pidof", 'echo 123')
        self.script("ctl.sh", 'echo "$@" >> "$FEATHER_DATA/calls"\nexit "${REPLY:-0}"')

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
            self.assertEqual(props["name"], "FeatherTune")
            self.assertEqual(manifest["name"], props["name"])
            self.assertEqual(manifest["state"], "/dev/feather_scene/mode")
            self.assertNotIn("Scene", props["description"])
            info = json.loads(archive.read("etc/build-info.json"))
            self.assertEqual(hashlib.sha256(archive.read("bin/feather")).hexdigest(), info["binary_sha256"])
            self.assertEqual(hashlib.sha256(archive.read("bin/cvchg.ko")).hexdigest(), info["kmod_binary_sha256"])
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
                                "service.sh", "action.sh", "webroot/app.js", "webroot/index.html", "webroot/style.css",
                                "bin/feather", "etc/build-info.json") and not name.startswith("scene/"):
                    self.assertEqual(archive.read(name), (ROOT / "module" / name).read_bytes(), name)
            for name, action in (("post-fs-data.sh", "install"), ("uninstall.sh", "uninstall")):
                self.assertIn(f'sh "$MODDIR/scene/manage.sh" {action} ', archive.read(name).decode())

    def test_webui_port_and_performance(self):
        edits = {
            "action.sh": (b"\nPORT=17891\n", b"\nPORT=${FEATHER_HTTP_PORT:-7891}\n"),
            "webroot/app.js": (b"127.0.0.1:17891", b"127.0.0.1:7891"),
            "webroot/index.html": (b"127.0.0.1:17891", b"127.0.0.1:7891"),
        }
        with ZipFile(ZIP) as archive:
            service = archive.read("service.sh")
            self.assertIn(b"export FEATHER_HTTP_PORT=17891\n", service)
            self.assertIn(b"scene_detach_supervisor ||", service)
            for name, (new, old) in edits.items():
                data = archive.read(name)
                self.assertIn(new, data, name)
                self.assertNotIn(b":7891", data, name)
                if name == "action.sh":
                    self.assertEqual(data.replace(new, old), (ROOT / "module" / name).read_bytes())
            html = archive.read("webroot/index.html").decode()
            for key in ("qmode", "mode", "m"):
                self.assertEqual(html.count(f'data-{key}="performance"'), 1)
                self.assertEqual(html.count(f'data-{key}="perf"'), 1)
            for group in ("modeSeg", "sheetMode"):
                self.assertIn(f'id="{group}" data-count="6"', html)
            self.assertIn("performance: '性能'", archive.read("webroot/app.js").decode())
            self.assertIn('[data-count="6"] { --seg-n: 6;', archive.read("webroot/style.css").decode())

    def test_callbacks(self):
        self.invoke("install")
        actions = ("init", "standby", "balance", "powersave", "performance", "fast", "stop")
        for action in actions:
            self.invoke(action)
        self.assertEqual((self.data / "calls").read_text().splitlines(), [
            "scene release", "scene release", "scene balance 123", "scene powersave 123",
            "scene performance 123", "scene fast 123", "scene release",
        ])
        self.invoke("unknown", False)
        self.invoke("fast", False, REPLY="1")

    def test_stopped_or_disabled(self):
        self.invoke("install")
        for marker in (self.mod / "disable", self.mod / "remove", self.data / "stop"):
            marker.touch()
            self.invoke("fast", False)
            marker.unlink()
        self.assertFalse((self.data / "calls").exists())

    def test_supervisor_only_moves_its_own_pid(self):
        group = self.root / "cgroup"
        destination = self.root / "cgroup.procs"
        with ZipFile(ZIP) as archive:
            source = archive.read("scene/supervisor.sh").decode()
        source = source.replace("/proc/$$/cgroup", str(group))
        source = source.replace("/sys/fs/cgroup/cgroup.procs", str(destination))
        for path in ("/", "/system", "/apps/uid_10100/pid_214", "/uid_10100/pid_214"):
            destination.unlink(missing_ok=True)
            group.write_text(f"4:freezer:/\n0::{path}\n")
            result = subprocess.run(["sh", "-c", source + "\nscene_detach_supervisor && echo $$"],
                                    capture_output=True, check=True, text=True)
            if "pid_" in path:
                self.assertEqual(destination.read_text(), result.stdout)
            else:
                self.assertFalse(destination.exists())

    def test_failed_snapshot_commit_then_uninstall(self):
        original = self.root / "powercfg.sh"
        original.write_text("old script")
        self.invoke("install")
        previous = (self.root / "powercfg.json").read_bytes()
        (self.scene / "powercfg.json").write_text("next")
        self.script("mv", 'case "$1" in */new) exit 1 ;; esac\nexec /bin/mv "$@"')
        self.invoke("install", False)
        self.assertTrue((self.state / "pending").exists())
        self.assertEqual((self.root / "powercfg.json").read_bytes(), previous)
        self.assertEqual((self.state / "installed/powercfg.json").read_bytes(), previous)
        self.invoke("uninstall")
        self.assertEqual(original.read_text(), "old script")
        self.assertFalse((self.root / "powercfg.json").exists())
        self.assertFalse(self.state.exists())

    def test_interrupted_file_pair_and_retry(self):
        target = self.root / "powercfg.json"
        target.write_text("old JSON")
        self.script("mv", 'case "$3" in */powercfg.json) exit 1 ;; esac\nexec /bin/mv "$@"')
        self.invoke("install", False)
        self.assertEqual(target.read_text(), "old JSON")
        self.assertFalse((self.root / "powercfg.sh").exists())
        (self.bin / "mv").unlink()
        self.invoke("install")
        self.assertEqual(target.read_bytes(), (self.scene / "powercfg.json").read_bytes())
        self.script("mv", 'case "$3" in */powercfg.json) exit 1 ;; esac\nexec /bin/mv "$@"')
        self.invoke("uninstall", False)
        self.assertTrue((self.state / "original/powercfg.json").exists())
        self.assertTrue((self.root / "powercfg.sh").exists())
        (self.bin / "mv").unlink()
        self.invoke("uninstall")
        self.assertEqual(target.read_text(), "old JSON")

    def test_interrupted_install_with_third_party_change(self):
        (self.root / "powercfg.sh").write_text("old")
        self.script("mv", 'case "$1" in */new) exit 1 ;; esac\nexec /bin/mv "$@"')
        self.invoke("install", False)
        target = self.root / "powercfg.json"
        target.write_text("other module")
        self.invoke("uninstall", False)
        self.assertEqual(target.read_text(), "other module")
        self.assertEqual((self.state / "original/powercfg.sh").read_text(), "old")

    def test_legacy_missing_snapshot(self):
        backup = self.state / "original"
        backup.mkdir(parents=True)
        (backup / "powercfg.sh").write_text("before")
        shutil.copy(self.scene / "powercfg.sh", self.root / "powercfg.sh")
        self.invoke("uninstall")
        self.assertEqual((self.root / "powercfg.sh").read_text(), "before")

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
