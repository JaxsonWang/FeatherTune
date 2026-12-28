"""Linux 下使用上游的假设备节点和真实 Rust 守护进程验证接口"""
import http.client
import os
import platform
import stat
import struct
import tempfile
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import unittest
from zipfile import ZipFile

from test_scene import ROOT, ZIP

sys.path.insert(0, str(ROOT / "tests"))
from test_policy_regressions import PolicyRegressions, wait_for


class SceneDaemon(PolicyRegressions):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="feather-scene-")
        stage = Path(cls.build.name)
        cls.binary = stage / "feather"
        if platform.machine() == "aarch64":
            with ZipFile(ZIP) as archive:
                cls.binary.write_bytes(archive.read("bin/feather"))
            cls.binary.chmod(0o755)
        else:
            from package import stage_sources
            stage_sources(stage)
            subprocess.run(["rustc", "--edition", "2021", "-O", stage / "rust/main.rs",
                            "-o", cls.binary], check=True)

    def test_webui_port(self):
        self.fg(1111, 5555)
        with ZipFile(ZIP) as archive:
            for name in ("service.sh", "scene/supervisor.sh", "action.sh", "bin/ctl.sh", "webroot/index.html", "webroot/app.js"):
                archive.extract(name, self.moddir)
        shutil.copy(self.binary, self.moddir / "bin/feather")
        (self.root / "bin/getprop").write_text('#!/bin/sh\n[ "$1" = sys.boot_completed ] && echo 1\n')
        am = self.root / "bin/am"
        am.write_text("""#!/bin/sh
for arg do
    case "$arg" in
        http://127.0.0.1:17891/#token=*) exit 0 ;;
    esac
done
exit 1
""")
        am.chmod(0o755)
        # 模拟旧端口被占用，并确保管理器继承的环境变量不会造成端口漂移
        self.env["FEATHER_HTTP_PORT"] = "7891"
        with socket.socket() as old_port:
            old_port.bind(("127.0.0.1", 7891))
            old_port.listen()
            ctl = ["sh", self.moddir / "bin/ctl.sh"]
            try:
                for command in ("start", "restart"):
                    subprocess.run([*ctl, command], check=True, env=self.env, timeout=20)
                    wait_for(lambda: (self.data / "control.sock").exists(), message="control socket")
                    wait_for(lambda: self.status().get("profile") == "daily", message=command)
                    for path in ("/", "/app.js"):
                        connection = http.client.HTTPConnection("127.0.0.1", 17891, timeout=4)
                        try:
                            connection.request("GET", path)
                            response = connection.getresponse()
                            self.assertEqual(response.status, 200)
                            self.assertIn(b"http://127.0.0.1:17891", response.read())
                            if path == "/":
                                self.assertIn("127.0.0.1:17891", response.getheader("Content-Security-Policy", ""))
                        finally:
                            connection.close()
                subprocess.run(["sh", self.moddir / "action.sh"], env=self.env, check=True, timeout=12)
            finally:
                subprocess.run([*ctl, "stop"], env=self.env, check=True, timeout=20)

    def prepare_scene(self):
        self.fg(1111, 5555)
        self.prefs = self.root / "global.xml"
        self.prefs.write_text('<map><boolean name="dynamic_control" value="true" /></map>')
        self.env["FEATHER_SCENE_PREFS"] = str(self.prefs)
        self.owner = self.fake / "proc/9000/stat"
        self.owner.parent.mkdir(parents=True, exist_ok=True)
        self.owner.write_text("9000 (scene-daemon) S " + "0 " * 18 + "123 0\n")
        self.mode_file = Path(self.env["FEATHER_DEV_ROOT"]) / "feather_scene/mode"
        pidof = self.root / "bin/pidof"
        pidof.write_text('#!/bin/sh\n[ "$1" = scene-daemon ] && echo 9000\n')
        pidof.chmod(0o755)
        self.start("daily")
        scene = self.moddir / "scene"
        scene.mkdir()
        (self.moddir / "bin").mkdir()
        shutil.copy(self.binary, self.moddir / "bin/feather")
        with ZipFile(ZIP) as archive:
            archive.extract("bin/ctl.sh", self.moddir)
            for name in ("manage.sh", "powercfg.sh", "powercfg.json"):
                script = archive.read(f"scene/{name}").decode()
                script = script.replace("/data/adb/modules/feather_tune", str(self.moddir))
                script = script.replace("DATA=/data/adb/feather\n", f"DATA={self.data}\n")
                script = script.replace("STATE=/data/adb/feather_scene", f"STATE={self.root}/adb/feather_scene")
                script = script.replace("ROOT=/data\n", f"ROOT={self.root}\n")
                (scene / name).write_text(script)
        subprocess.run(["sh", scene / "manage.sh", "install"], env=self.env, check=True)
        self.entry = ["sh", self.root / "powercfg.sh"]

    def callback(self, action, success=True):
        result = subprocess.run([*self.entry, action, "com.example.app"], env=self.env,
                                timeout=8, capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, success, (result.stdout, result.stderr))

    def test_scene_modes(self):
        self.prepare_scene()
        config = self.data / "config.ini"
        before = config.read_bytes(), config.stat().st_mtime_ns
        for action, mode, profile in (
            ("powersave", "battery", "battery"), ("balance", "auto", "daily"),
            ("performance", "performance", "performance"), ("fast", "perf", "perf"),
        ):
            self.callback(action)
            self.assertEqual(self.status()["mode"], mode)
            wait_for(lambda: self.status()["profile"] == profile, message=profile)
            self.assertEqual(self.mode_file.read_text().strip(), action)
            stamp = self.mode_file.stat().st_mtime_ns
            self.callback(action)
            self.assertEqual(stamp, self.mode_file.stat().st_mtime_ns)
        self.assertEqual(before, (config.read_bytes(), config.stat().st_mtime_ns))
        self.cmd("restore-sched")
        self.callback("balance", False)
        self.assertFalse(self.mode_file.exists())
        self.assertEqual(self.status()["profile"], "sched_off")


    def test_scene_private_mode_files(self):
        # 复现真机管理器传给守护进程的宽松 umask
        previous = os.umask(0)
        try:
            self.prepare_scene()
        finally:
            os.umask(previous)
        for action in ("performance", "fast", "balance", "powersave"):
            self.callback(action)
            self.assertEqual(stat.S_IMODE(self.mode_file.parent.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(self.mode_file.stat().st_mode), 0o600)
            self.assertEqual(self.mode_file.read_text().strip(), action)
            self.assertFalse(self.mode_file.with_name("mode.new").exists())
        self.callback("stop")
        self.assertFalse(self.mode_file.exists())

    def test_scene_repairs_old_permissions(self):
        directory = Path(self.env["FEATHER_DEV_ROOT"]) / "feather_scene"
        directory.mkdir(parents=True)
        directory.chmod(0o777)
        for name in ("mode", "mode.new"):
            (directory / name).write_text("fast\n")
            (directory / name).chmod(0o666)
        self.prepare_scene()
        self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
        self.assertFalse(self.mode_file.exists())
        self.assertFalse((directory / "mode.new").exists())
        self.callback("balance")
        self.assertEqual(stat.S_IMODE(self.mode_file.stat().st_mode), 0o600)

    def test_scene_refuses_redirected_directory(self):
        dev = Path(self.env["FEATHER_DEV_ROOT"])
        dev.mkdir(exist_ok=True)
        other = self.root / "other"
        other.mkdir()
        (other / "mode").write_text("unrelated")
        (dev / "feather_scene").symlink_to(other)
        self.prepare_scene()
        self.callback("fast", False)
        self.assertEqual((other / "mode").read_text(), "unrelated")
        self.assertEqual(self.status()["mode"], "auto")

    def test_performance_caps_and_touch(self):
        # 向假触屏 FIFO 注入 Linux input_event，覆盖实际 poll 和离手定时器
        self.env["FEATHER_DEV_ROOT"] = str(self.fake / "dev")
        with (self.fake / "dev/input/event0").open("r+b", buffering=0) as touch:
            self.prepare_scene()
            self.callback("performance")
            idle = ("2880000", "3628800")
            full = ("3628800", "4608000")
            wait_for(lambda: self.caps() == idle, message="performance idle")
            status = self.status()
            self.assertEqual((status["cap_perf_pct"], status["cap_prime_pct"]), ("88", "82"))
            self.assertEqual((status["adpf_active"], status["adpf_mode"]), ("1", "performance"))
            touch.write(struct.pack("=qqHHi", 0, 0, 1, 0x14a, 1))
            wait_for(lambda: self.caps() == full, message="touch boost")
            touch.write(struct.pack("=qqHHi", 0, 0, 1, 0x14a, 0))
            wait_for(lambda: self.caps() == idle, message="touch release")
            self.callback("fast")
            self.assertEqual(self.caps(), full)
            self.assertEqual(self.status()["adpf_mode"], "perf")
            self.callback("performance")
            self.assertEqual(self.caps(), idle)
            self.callback("stop")
            wait_for(lambda: self.status()["profile"] == "daily", message="auto restored")

    def test_performance_launch_and_screen_off(self):
        self.prepare_scene()
        self.callback("performance")
        idle = ("2880000", "3628800")
        wait_for(lambda: self.caps() == idle, message="initial idle")
        self.fg(1111, 4242)
        wait_for(lambda: self.caps() == ("3628800", "4608000"), message="app launch")
        wait_for(lambda: self.caps() == idle, message="launch boost expired")
        brightness = self.fake / "sys/class/backlight/panel0-backlight/brightness"
        brightness.write_text("0\n")
        wait_for(lambda: self.status()["profile"] == "sleep", message="screen off")
        self.assertEqual(self.status()["adpf_active"], "0")
        brightness.write_text("120\n")
        wait_for(lambda: self.status()["profile"] == "performance", message="screen on")
        self.assertEqual(self.status()["adpf_mode"], "performance")

    def test_performance_manual_and_app_priority(self):
        self.prepare_scene()
        self.assertIn("applied=performance", self.cmd("mode performance"))
        self.daemon.terminate()
        self.daemon.wait(timeout=8)
        self.start("performance")
        self.callback("powersave")
        self.assertIn("ok=app:", self.cmd("app set com.test.app performance"))
        self.assertEqual(self.status()["profile"], "performance")
        self.assertIn("ok=deleted:", self.cmd("app del com.test.app"))
        self.assertEqual(self.status()["profile"], "battery")
        self.callback("stop")
        self.assertEqual(self.status()["mode"], "performance")
        self.assertEqual(self.status()["profile"], "performance")

    def test_scene_release(self):
        self.prepare_scene()
        self.cmd("mode daily")
        self.callback("performance")
        self.assertIn("applied=", self.cmd("set intensity 44"))
        self.assertEqual(self.status()["mode"], "performance")
        self.callback("standby")
        self.assertEqual(self.status()["mode"], "daily")
        self.assertFalse(self.mode_file.exists())
        self.callback("fast")
        self.cmd("mode battery")
        self.callback("stop")
        self.assertEqual(self.status()["mode"], "battery")
        self.assertIn("intensity=44", (self.data / "config.ini").read_text())
        self.callback("performance")
        self.cmd("restore")
        self.callback("balance", False)
        self.assertEqual(self.status()["profile"], "off")

    def test_scene_exit_without_callback(self):
        self.prepare_scene()
        self.callback("powersave")
        self.prefs.write_text('<map><boolean name="dynamic_control" value="false" /></map>')
        wait_for(lambda: self.status()["mode"] == "auto", message="Scene switch disabled")
        self.callback("fast", False)
        self.prefs.write_text('<map><boolean name="dynamic_control" value="true" /></map>')
        self.callback("fast")
        self.owner.write_text(self.owner.read_text().replace("123 0", "456 0"))
        wait_for(lambda: not self.mode_file.exists(), message="Scene PID reused")
        self.assertEqual(self.status()["mode"], "auto")
        self.callback("fast")
        self.owner.unlink()
        wait_for(lambda: not self.mode_file.exists(), message="Scene daemon exited")
        wait_for(lambda: self.status()["profile"] == "daily", message="daily restored")

    def test_scene_offline(self):
        self.prepare_scene()
        self.callback("fast")
        self.daemon.terminate()
        self.daemon.wait(timeout=8)
        self.assertFalse(self.mode_file.exists())
        self.callback("powersave", False)
        self.assertIn("mode=auto", (self.data / "config.ini").read_text())
        self.start("daily")
        self.assertEqual(self.status()["mode"], "auto")


if __name__ == "__main__":
    tests = [f"SceneDaemon.{name}" for name in vars(SceneDaemon) if name.startswith("test_")]
    unittest.main(defaultTest=tests, verbosity=2)
