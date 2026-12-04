"""Exercise vehicle-share guidance through the real Qt configuration bridge."""
import copy
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")

from PySide6.QtCore import QCoreApplication, QEvent, QMetaObject, QObject, Qt
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtTest import QTest

from squad_v2.config import DEFAULTS
from squad_v2.qt_preferences import UiPreferences
from squad_v2.qt_runner import create_application, create_ui
from squad_v2.qt_selfcheck import CheckEngine, CheckTransport, pump


PAIR_CODE = "fixture-squad-code"
PEER_ADDRESS = "ws://192.0.2.99:8766"


class ShareFixture(CheckEngine):
    connected = False
    data_age = None
    share_error = ""

    def status(self):
        state = super().status()
        state["vehicle_share"]["connected"] = self.connected
        state["vehicle_share"]["data_age"] = self.data_age
        state["vehicle_share"]["error"] = self.share_error
        return state

    def pairing_info(self):
        if self.cfg["vehicle_role"] == "driver":
            return {"port": 8766, "pair_code": PAIR_CODE}
        return None

    def configure(self, cfg):
        self.connected = False
        self.share_error = ""
        super().configure(cfg)


class VehicleShareGuidanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_application(["Vehicle share guidance"])

    def wait_for(self, predicate):
        deadline = time.monotonic() + 6.0
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(.01)
        self.fail("Qt update timed out")

    def click(self, button):
        self.assertTrue(button.property("enabled"))
        self.assertTrue(QMetaObject.invokeMethod(button, "clicked", Qt.DirectConnection))

    def type_into(self, window, field, text):
        field.forceActiveFocus()
        QTest.keyClick(window, Qt.Key_A, Qt.ControlModifier)
        event = QInputMethodEvent()
        event.setCommitString(text)
        QCoreApplication.sendEvent(field, event)
        self.assertEqual(field.property("text"), text)

    def test_applied_roles_and_credentials_explain_and_gate_start(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, SQUAD_DATA_DIR=temporary):
            root = Path(temporary)
            cfg = copy.deepcopy(DEFAULTS)
            cfg.update(operation_mode="vehicle", lan_ip="192.0.2.10")
            prefs = UiPreferences(root / "ui.json")
            prefs.update("motion", "off")
            transport = CheckTransport()
            engine = ShareFixture(cfg, transport)
            ui, bridge, _, _ = create_ui(cfg, offline=True, preferences=prefs,
                                         services={"engine": engine, "transport": transport})
            window = ui.rootObjects()[0]

            def item(name):
                result = window.findChild(QObject, name)
                self.assertIsNotNone(result, name)
                return result

            try:
                window.setProperty("page", "pair")
                pump(self.app, .2)
                start = item("vehicleShareStart")
                hint = item("vehicleShareNextStep")
                toggle = item("vehicleShareEnable")
                apply = item("vehicleShareApply")
                address = item("vehicleSharePeerAddress")
                code = item("pairCode")
                save = item("vehicleShareSaveCredentials")
                self.assertFalse(start.property("enabled"))
                self.assertIn("应用角色", hint.property("text"))

                bridge.applyConfig({"vehicle_role": "driver"})
                self.wait_for(lambda: bridge.config["vehicle_role"] == "driver" and not bridge.busy)
                self.assertIn("启用车况共享", hint.property("text"))
                self.assertEqual(code.property("text"), "")
                self.click(toggle)
                self.assertFalse(start.property("enabled"))
                self.assertIn("应用共享开关", hint.property("text"))
                self.click(apply)
                self.wait_for(lambda: start.property("enabled"))
                self.click(start)
                self.wait_for(lambda: bridge.view["shareRunning"])
                self.assertFalse(bridge.view["shareConnected"])
                self.assertIn("发给炮手", hint.property("text"))
                self.assertTrue(code.property("displayText"))
                self.assertNotEqual(code.property("displayText"), PAIR_CODE)
                engine.connected = True
                self.wait_for(lambda: "炮手已连接" in hint.property("text"))

                bridge.applyConfig({"vehicle_role": "gunner", "gunner_receive_only": True})
                self.wait_for(lambda: bridge.config["vehicle_role"] == "gunner" and not bridge.busy)
                self.wait_for(lambda: "填入驾驶员" in hint.property("text"))
                self.assertFalse(start.property("enabled"))
                self.type_into(window, address, PEER_ADDRESS)
                self.type_into(window, code, PAIR_CODE)
                self.assertIn("保存接收信息", hint.property("text"))
                self.assertFalse(start.property("enabled"))

                # A config write elsewhere must not replace the unsaved address or code draft.
                bridge.applyConfig({"channel": "B"})
                self.wait_for(lambda: bridge.config["channel"] == "B" and not bridge.busy)
                self.assertEqual(address.property("text"), PEER_ADDRESS)
                self.assertEqual(code.property("text"), PAIR_CODE)
                self.click(save)
                self.wait_for(lambda: start.property("enabled"))
                self.assertEqual(bridge.config["vehicle_share"]["pair_code"], PAIR_CODE)
                persisted = json.loads((root / "desktop" / "settings.json").read_text(encoding="utf-8"))
                self.assertEqual(persisted["vehicle_share"]["pair_code"], "")
                self.assertIn("接收信息已保存", hint.property("text"))
                self.click(start)
                self.wait_for(lambda: bridge.view["shareRunning"])
                self.assertIn("正在连接驾驶员", hint.property("text"))
                self.assertFalse(start.property("enabled"))
                for error, text in (
                    ("protocol_mismatch", "协议版本不兼容"),
                    ("pair_code_rejected", "拒绝了配对码"),
                    ("peer_busy", "另一个炮手占用"),
                    ("handshake_rejected", "确认两端版本相同"),
                ):
                    with self.subTest(error=error):
                        engine.share_error = error
                        self.wait_for(lambda: text in hint.property("text"))
                engine.share_error = ""
                engine.connected = True
                self.wait_for(lambda: "已连接驾驶员，等待有效 HUD" in hint.property("text"))
                engine.data_age = .2
                self.wait_for(lambda: "车况来自驾驶员端" in hint.property("text"))
            finally:
                window.hide()
                ui.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.app.processEvents()
                bridge.close_blocking()


if __name__ == "__main__":
    unittest.main()
