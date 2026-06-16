"""検出した ArUco マーカーを吸盤でピックする (Phase 3 - 実ピック)。

シーケンス:
  1. マーカー検出 -> 較正変換でロボットXYを取得
  2. その真上(hover高さ)へ移動
  3. ピックZ(接触高さ - 押し込み)まで降下
  4. 吸盤ON
  5. 持ち上げ(hover高さへ)
  6. Enter で吸盤OFF(離す)

前提:
  - aruco_detector 起動済み(/aruco/marker_point)
  - コントロールスタック起動済み(/PTP_action, /dobot_suction_cup_service)
  - 較正済み(~/.dobot_handeye.npz)
  - 吸盤装着・MAGICIAN_TOOL=suction_cup でスタック起動推奨

使い方:
  ros2 run dobot_vision pick_marker --pick-z -15 --hover 50 --press 2

注意: ピックZ・XYは setup により変わる。必ず安全に確認した値を渡すこと。
"""
import os
import time
import argparse
import numpy as np

import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient
from geometry_msgs.msg import PointStamped
from dobot_msgs.action import PointToPoint
from dobot_msgs.srv import SuctionCupControl

CALIB_PATH = os.path.expanduser('~/.dobot_handeye.npz')


class PickMarker(Node):
    def __init__(self, args):
        super().__init__('pick_marker')
        self.a = args
        if not os.path.exists(CALIB_PATH):
            raise SystemExit(f"較正ファイルなし: {CALIB_PATH}")
        d = np.load(CALIB_PATH)
        self.R, self.t = d['R'], d['t']
        self.s = float(d['s']) if 's' in d.files else 1.0
        # アフィン(A,b)があれば優先（より柔軟）
        self.A = d['A'] if 'A' in d.files else None
        self.b = d['b'] if 'b' in d.files else None
        self._mode = 'affine' if self.A is not None else 'similarity'

        self.cam = None
        self.cam_stamp = 0.0
        self.create_subscription(PointStamped, '/aruco/marker_point', self._cam_cb, 10)
        self._ptp = ActionClient(self, PointToPoint, 'PTP_action')
        self._suction = self.create_client(SuctionCupControl, '/dobot_suction_cup_service')

    def _cam_cb(self, msg):
        self.cam = np.array([msg.point.x, msg.point.y, msg.point.z]) * 1000.0
        self.cam_stamp = time.time()

    def spin_for(self, sec):
        end = time.time() + sec
        while time.time() < end and rclpy.ok():
            rclpy.spin_once(self, timeout_sec=0.05)

    def get_marker_xy(self, n=10):
        samples = []
        for _ in range(n * 2):
            self.spin_for(0.05)
            if self.cam is not None and (time.time() - self.cam_stamp) < 1.0:
                samples.append(self.cam.copy())
            if len(samples) >= n:
                break
        if len(samples) < 3:
            return None
        cam = np.mean(samples, axis=0)
        if self.A is not None:
            rob = self.A @ cam + self.b
        else:
            rob = self.s * (self.R @ cam) + self.t
        return rob

    def move(self, pose, vel=None, acc=None):
        vel = vel if vel is not None else self.a.vel
        acc = acc if acc is not None else self.a.acc
        if not self._ptp.wait_for_server(timeout_sec=5.0):
            raise RuntimeError("PTP_action サーバ未検出")
        goal = PointToPoint.Goal()
        goal.target_pose = [float(p) for p in pose]
        goal.motion_type = 1
        goal.velocity_ratio = vel
        goal.acceleration_ratio = acc
        sf = self._ptp.send_goal_async(goal)
        rclpy.spin_until_future_complete(self, sf)
        gh = sf.result()
        if not gh.accepted:
            print(f"  Goal拒否: {pose} (範囲外/IK解なし)")
            return False
        rf = gh.get_result_async()
        rclpy.spin_until_future_complete(self, rf, timeout_sec=30.0)
        return True

    def suction(self, on):
        if not self._suction.wait_for_service(timeout_sec=5.0):
            print("  吸盤サービス未検出"); return False
        req = SuctionCupControl.Request()
        req.enable_suction = on
        fut = self._suction.call_async(req)
        rclpy.spin_until_future_complete(self, fut, timeout_sec=5.0)
        return True

    def run(self):
        print("マーカー検出中…")
        rob = self.get_marker_xy()
        if rob is None:
            print("★マーカー未検出。検出ウィンドウを確認。"); return
        mx, my = float(rob[0]), float(rob[1])
        # 一定オフセット補正(吸盤先端とマーカー貼付位置の差を打ち消す)
        px, py = mx + self.a.dx, my + self.a.dy
        hover_z = self.a.hover
        pick_z = self.a.pick_z - self.a.press  # 押し込み分下げる

        print("\n==== ピック計画 ====")
        print(f"  マーカー ロボットXY = ({mx:.1f}, {my:.1f})")
        print(f"  オフセット補正 dx={self.a.dx} dy={self.a.dy}")
        print(f"  着地目標XY    = ({px:.1f}, {py:.1f})")
        print(f"  真上hover Z = {hover_z}")
        print(f"  降下Z = {pick_z}  (接触{self.a.pick_z} - 押込み{self.a.press})")
        print(f"  速度 {self.a.vel} 加速 {self.a.acc}")
        ans = input("実行しますか? [Enter=実行 / q=中止]: ").strip().lower()
        if ans == 'q':
            print("中止しました。"); return

        print("\n[1] 真上へ移動")
        if not self.move([px, py, hover_z, 0.0]):
            return
        print("[2] 降下")
        if not self.move([px, py, pick_z, 0.0], vel=0.15, acc=0.15):
            return
        print("[3] 吸盤ON")
        self.suction(True)
        self.spin_for(1.0)
        print("[4] 持ち上げ")
        self.move([px, py, hover_z, 0.0], vel=0.2, acc=0.2)

        print("\n持ち上げました。物体は吸着していますか?")
        input("Enter で吸盤OFF(離す) ... ")
        print("[5] 吸盤OFF")
        self.suction(False)
        print("完了。")


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--pick-z', type=float, default=-15.0, help='接触Z[mm]')
    p.add_argument('--press', type=float, default=2.0, help='接触からの押込み[mm]')
    p.add_argument('--hover', type=float, default=50.0, help='真上のhover高さ[mm]')
    p.add_argument('--dx', type=float, default=0.0, help='XオフセットmM補正(着地点を+X方向へ)')
    p.add_argument('--dy', type=float, default=0.0, help='Yオフセット補正[mm]')
    p.add_argument('--vel', type=float, default=0.2)
    p.add_argument('--acc', type=float, default=0.2)
    args, ros_args = p.parse_known_args()

    rclpy.init(args=ros_args)
    try:
        node = PickMarker(args)
    except SystemExit as e:
        print(e); return
    try:
        node.run()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
