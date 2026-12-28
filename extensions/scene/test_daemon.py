"""Linux 下使用上游的假设备节点和真实 Rust 守护进程验证接口"""
import shutil
import subprocess
import sys
import unittest
from zipfile import ZipFile

from test_scene import ROOT, ZIP

sys.path.insert(0, str(ROOT / "tests"))
from test_policy_regressions import PolicyRegressions, wait_for


class SceneDaemon(PolicyRegressions):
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
    unittest.main(defaultTest="SceneDaemon.test_scene_modes", verbosity=2)
