"""Linux 下使用上游的假设备节点和真实 Rust 守护进程验证接口"""
import http.client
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
    def test_webui_port(self):
        self.fg(1111, 5555)
        with ZipFile(ZIP) as archive:
            for name in ("service.sh", "action.sh", "bin/ctl.sh", "webroot/index.html", "webroot/app.js"):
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

    def test_scene_modes(self):
        self.fg(1111, 5555)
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
        entry = ["sh", self.root / "powercfg.sh"]
        for action, mode, profile in (
            ("powersave", "battery", "battery"), ("balance", "auto", "daily"),
            ("performance", "perf", "perf"), ("fast", "perf", "perf"),
        ):
            subprocess.run([*entry, action, "com.example.app"], env=self.env, check=True, timeout=8)
            self.assertEqual(self.status()["mode"], mode)
            wait_for(lambda: self.status()["profile"] == profile, message=profile)
            self.assertEqual((self.root / "adb/feather_scene/mode").read_text().strip(), action)
        self.cmd("restore-sched")
        result = subprocess.run([*entry, "balance"], env=self.env, timeout=8)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.status()["profile"], "sched_off")


if __name__ == "__main__":
    unittest.main(defaultTest=["SceneDaemon.test_scene_modes", "SceneDaemon.test_webui_port"], verbosity=2)
