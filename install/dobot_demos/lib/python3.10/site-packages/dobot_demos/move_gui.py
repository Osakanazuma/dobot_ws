import sys
import threading

import rclpy
from rclpy.action import ActionClient
from rclpy.node import Node
from std_msgs.msg import Float64MultiArray

from dobot_msgs.action import PointToPoint

from PyQt5.QtCore import Qt, pyqtSignal, QObject, QTimer
from PyQt5.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QDoubleSpinBox,
    QGridLayout, QVBoxLayout, QHBoxLayout, QComboBox, QTextEdit, QGroupBox
)


MOTION_TYPES = {
    "関節補間(直交座標)": 1,
    "直線(直交座標)":     2,
    "関節補間(関節座標)": 4,
    "直線(関節座標)":     5,
}


class DobotRosNode(Node, QObject):
    pose_updated = pyqtSignal(list)
    log_message = pyqtSignal(str)
    goal_finished = pyqtSignal()

    def __init__(self):
        Node.__init__(self, 'dobot_move_gui')
        QObject.__init__(self)
        self._action_client = ActionClient(self, PointToPoint, 'PTP_action')
        self._pose_sub = self.create_subscription(
            Float64MultiArray, '/dobot_pose_raw', self._pose_cb, 10
        )
        self._goal_handle = None

    def _pose_cb(self, msg):
        # /dobot_pose_raw の位置はメートル単位。X/Y/Z は mm に変換、R は度のまま。
        if len(msg.data) >= 4:
            x, y, z, r = msg.data[:4]
            self.pose_updated.emit([x * 1000.0, y * 1000.0, z * 1000.0, r])

    def send_goal(self, target, motion_type, vel, acc):
        if not self._action_client.wait_for_server(timeout_sec=2.0):
            self.log_message.emit("ERROR: PTP_action サーバが見つかりません")
            return

        goal_msg = PointToPoint.Goal()
        goal_msg.target_pose = target
        goal_msg.motion_type = motion_type
        goal_msg.velocity_ratio = vel
        goal_msg.acceleration_ratio = acc

        self.log_message.emit(
            f"送信: type={motion_type} pose={target} v={vel} a={acc}"
        )
        future = self._action_client.send_goal_async(goal_msg)
        future.add_done_callback(self._goal_response_cb)

    def _goal_response_cb(self, future):
        gh = future.result()
        if not gh.accepted:
            self.log_message.emit("Goal が拒否されました（範囲外/IK解なし）")
            self.goal_finished.emit()
            return
        self._goal_handle = gh
        self.log_message.emit("Goal 受理 — 動作中…")
        gh.get_result_async().add_done_callback(self._result_cb)

    def _result_cb(self, future):
        result = future.result().result
        self.log_message.emit(f"動作完了: {result}")
        self._goal_handle = None
        self.goal_finished.emit()

    def cancel_goal(self):
        if self._goal_handle is None:
            self.log_message.emit("キャンセル対象なし")
            return
        self.log_message.emit("動作をキャンセル中…")
        self._goal_handle.cancel_goal_async()


class MoveGui(QWidget):
    def __init__(self, node: DobotRosNode):
        super().__init__()
        self.node = node
        self.setWindowTitle("Dobot Magician - 座標移動GUI")
        self._build_ui()

        self.node.pose_updated.connect(self._on_pose)
        self.node.log_message.connect(self._on_log)
        self.node.goal_finished.connect(lambda: self.move_btn.setEnabled(True))

    def _build_ui(self):
        # 現在位置表示
        cur_group = QGroupBox("現在位置 (/dobot_pose_raw)")
        cur_layout = QGridLayout()
        self.cur_labels = {}
        for i, name in enumerate(["X [mm]", "Y [mm]", "Z [mm]", "R [°]"]):
            cur_layout.addWidget(QLabel(name), 0, i)
            lbl = QLabel("---")
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet("font-family: monospace; font-size: 14pt;")
            cur_layout.addWidget(lbl, 1, i)
            self.cur_labels[i] = lbl
        cur_group.setLayout(cur_layout)

        # 目標位置入力
        tgt_group = QGroupBox("目標位置")
        tgt_layout = QGridLayout()
        self.spin = {}
        ranges = [("X [mm]", -300, 300, 200), ("Y [mm]", -300, 300, 0),
                  ("Z [mm]", -150, 200, 50), ("R [°]", -180, 180, 0)]
        for i, (name, mn, mx, default) in enumerate(ranges):
            tgt_layout.addWidget(QLabel(name), 0, i)
            sb = QDoubleSpinBox()
            sb.setRange(mn, mx)
            sb.setDecimals(2)
            sb.setSingleStep(5.0)
            sb.setValue(default)
            tgt_layout.addWidget(sb, 1, i)
            self.spin[i] = sb

        # 現在位置を目標へコピーボタン
        copy_btn = QPushButton("現在位置を取り込み")
        copy_btn.clicked.connect(self._copy_current)
        tgt_layout.addWidget(copy_btn, 2, 0, 1, 4)
        tgt_group.setLayout(tgt_layout)

        # 動作パラメータ
        param_group = QGroupBox("動作パラメータ")
        p_layout = QGridLayout()
        p_layout.addWidget(QLabel("動作タイプ"), 0, 0)
        self.motion_combo = QComboBox()
        self.motion_combo.addItems(MOTION_TYPES.keys())
        p_layout.addWidget(self.motion_combo, 0, 1)

        p_layout.addWidget(QLabel("速度比 (0-1)"), 1, 0)
        self.vel_spin = QDoubleSpinBox()
        self.vel_spin.setRange(0.05, 1.0)
        self.vel_spin.setSingleStep(0.05)
        self.vel_spin.setValue(0.3)
        p_layout.addWidget(self.vel_spin, 1, 1)

        p_layout.addWidget(QLabel("加速度比 (0-1)"), 2, 0)
        self.acc_spin = QDoubleSpinBox()
        self.acc_spin.setRange(0.05, 1.0)
        self.acc_spin.setSingleStep(0.05)
        self.acc_spin.setValue(0.3)
        p_layout.addWidget(self.acc_spin, 2, 1)
        param_group.setLayout(p_layout)

        # ボタン
        btn_layout = QHBoxLayout()
        self.move_btn = QPushButton("移動 ▶")
        self.move_btn.setStyleSheet("font-size: 14pt; padding: 8px;")
        self.move_btn.clicked.connect(self._on_move)
        self.cancel_btn = QPushButton("停止 ■")
        self.cancel_btn.setStyleSheet("font-size: 14pt; padding: 8px;")
        self.cancel_btn.clicked.connect(self.node.cancel_goal)
        btn_layout.addWidget(self.move_btn)
        btn_layout.addWidget(self.cancel_btn)

        # ログ
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(150)

        layout = QVBoxLayout()
        layout.addWidget(cur_group)
        layout.addWidget(tgt_group)
        layout.addWidget(param_group)
        layout.addLayout(btn_layout)
        layout.addWidget(QLabel("ログ:"))
        layout.addWidget(self.log)
        self.setLayout(layout)
        self.resize(500, 600)

    def _on_pose(self, pose):
        for i, v in enumerate(pose):
            self.cur_labels[i].setText(f"{v:.2f}")

    def _on_log(self, msg):
        self.log.append(msg)

    def _on_move(self):
        target = [float(self.spin[i].value()) for i in range(4)]
        motion_type = MOTION_TYPES[self.motion_combo.currentText()]
        vel = float(self.vel_spin.value())
        acc = float(self.acc_spin.value())
        self.move_btn.setEnabled(False)
        self.node.send_goal(target, motion_type, vel, acc)

    def _copy_current(self):
        for i, lbl in self.cur_labels.items():
            try:
                self.spin[i].setValue(float(lbl.text()))
            except ValueError:
                pass


def ros_spin(node):
    rclpy.spin(node)


def main():
    rclpy.init()
    node = DobotRosNode()
    spin_thread = threading.Thread(target=ros_spin, args=(node,), daemon=True)
    spin_thread.start()

    app = QApplication(sys.argv)
    gui = MoveGui(node)
    gui.show()

    ret = app.exec_()

    node.destroy_node()
    rclpy.shutdown()
    sys.exit(ret)


if __name__ == '__main__':
    main()
