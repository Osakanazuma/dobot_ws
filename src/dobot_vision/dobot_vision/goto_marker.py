"""検出した ArUco マーカーの真上にアームを移動する (Phase 3)。

前提:
  - `ros2 run dobot_vision aruco_detector --id 0` 起動済み
  - dobot コントロールスタック起動済み (/PTP_action が利用可能)
  - 較正済み (~/.dobot_handeye.npz が存在)

動作:
  最新のマーカー位置(カメラ座標)を較正変換でロボット座標へ変換し、
  そのXYの真上 (指定の安全な高さZ) へ PTP で移動する。

使い方:
  ros2 run dobot_vision goto_marker --z 50 --vel 0.3
  端末で Enter を押すたびに、その時点のマーカー位置へ移動。
"""
import os
import sys
import select
import argparse
import numpy as np

import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient
from geometry_msgs.msg import PointStamped

from dobot_msgs.action import PointToPoint

CALIB_PATH = os.path.expanduser('~/.dobot_handeye.npz')


class GotoMarker(Node):
    def __init__(self, hover_z, vel, acc):
        super().__init__('goto_marker')
        self.hover_z = hover_z
        self.vel = vel
        self.acc = acc

        if not os.path.exists(CALIB_PATH):
            self.get_logger().error(
                f"較正ファイルがありません: {CALIB_PATH} 先に calibrate を実行してください。")
            raise SystemExit(1)
        data = np.load(CALIB_PATH)
        self.R = data['R']
        self.t = data['t']
        self.s = float(data['s']) if 's' in data.files else 1.0
        # アフィン (A,b) があれば優先（より柔軟で精度が高い）
        self.A = data['A'] if 'A' in data.files else None
        self.b = data['b'] if 'b' in data.files else None
        mode = 'affine' if self.A is not None else 'similarity'
        self.get_logger().info(
            f"較正読込OK [{mode}] 平均誤差 {float(data['mean_err']):.2f}mm")

        self.cam = None
        self.create_subscription(PointStamped, '/aruco/marker_point',
                                 self._cam_cb, 10)
        self._client = ActionClient(self, PointToPoint, 'PTP_action')
        self.timer = self.create_timer(0.1, self._loop)
        print("\nマーカーを置いて Enter -> その真上へ移動 / q+Enter で終了\n")

    def _cam_cb(self, msg):
        self.cam = np.array([msg.point.x, msg.point.y, msg.point.z]) * 1000.0

    def cam_to_robot(self, cam_mm):
        if self.A is not None:
            return self.A @ cam_mm + self.b
        return self.s * (self.R @ cam_mm) + self.t

    def _loop(self):
        dr, _, _ = select.select([sys.stdin], [], [], 0)
        if not dr:
            return
        line = sys.stdin.readline().strip().lower()
        if line == 'q':
            rclpy.shutdown()
            return
        if line == '':
            self._go()

    def _go(self):
        if self.cam is None:
            print("!! マーカー未検出。検出ウィンドウに写っているか確認。")
            return
        rob = self.cam_to_robot(self.cam)
        target = [float(rob[0]), float(rob[1]), float(self.hover_z), 0.0]
        print(f"マーカー robot(mm)={np.round(rob,1)} -> 移動先(真上)={np.round(target,1)}")

        if not self._client.wait_for_server(timeout_sec=2.0):
            print("!! PTP_action サーバ未検出")
            return
        goal = PointToPoint.Goal()
        goal.target_pose = target
        goal.motion_type = 1  # 関節補間(直交座標)
        goal.velocity_ratio = self.vel
        goal.acceleration_ratio = self.acc
        self._client.send_goal_async(goal).add_done_callback(self._resp)

    def _resp(self, future):
        gh = future.result()
        if not gh.accepted:
            print("Goal 拒否(範囲外/IK解なし)。Z高さや位置を見直してください。")
            return
        print("移動開始…")
        gh.get_result_async().add_done_callback(
            lambda f: print("移動完了。次のマーカー位置で Enter。"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--z', type=float, default=50.0,
                        help='マーカー真上のホバー高さ[mm] (default 50)')
    parser.add_argument('--vel', type=float, default=0.3)
    parser.add_argument('--acc', type=float, default=0.3)
    args, ros_args = parser.parse_known_args()

    rclpy.init(args=ros_args)
    try:
        node = GotoMarker(args.z, args.vel, args.acc)
    except SystemExit:
        return
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
