"""Pick & Place: source-id のマーカーを吸盤で掴み、dest-id の真上で離す。

前提:
  - 検出器を全ID検出モードで起動: ros2 run dobot_vision aruco_detector --sizes "2:16,3:16"
    (または --id 指定なしでサイズを必要な分だけ指定。サイズが不明はdefault値)
  - 較正済み(~/.dobot_handeye.npz)
  - 吸盤装着・コントロールスタック起動済み

シーケンス:
  1. source 真上(hover) へ移動
  2. 降下 (--pick-z - --press)
  3. 吸盤ON
  4. 持ち上げ (hover)
  5. dest 真上(--place-z) へ移動
  6. 吸盤OFF (離す)
  7. Enterで終了

使い方:
  ros2 run dobot_vision pick_and_place --source-id 2 --dest-id 3 --pick-z -15 --dx 50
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


class PickAndPlace(Node):
    def __init__(self, args):
        super().__init__('pick_and_place')
        self.a = args
        if not os.path.exists(CALIB_PATH):
            raise SystemExit(f"較正ファイルなし: {CALIB_PATH}")
        d = np.load(CALIB_PATH)
        self.R, self.t = d['R'], d['t']
        self.s = float(d['s']) if 's' in d.files else 1.0
        self.A = d['A'] if 'A' in d.files else None
        self.b = d['b'] if 'b' in d.files else None
        self._mode = 'affine' if self.A is not None else 'similarity'

        self.cam = {args.source_id: None, args.dest_id: None}
        self.stamp = {args.source_id: 0.0, args.dest_id: 0.0}

        self.create_subscription(
            PointStamped, f'/aruco/marker_{args.source_id}',
            lambda m: self._cam_cb(args.source_id, m), 10)
        self.create_subscription(
            PointStamped, f'/aruco/marker_{args.dest_id}',
            lambda m: self._cam_cb(args.dest_id, m), 10)

        self._ptp = ActionClient(self, PointToPoint, 'PTP_action')
        self._suction = self.create_client(SuctionCupControl, '/dobot_suction_cup_service')

    def _cam_cb(self, mid, msg):
        self.cam[mid] = np.array([msg.point.x, msg.point.y, msg.point.z]) * 1000.0
        self.stamp[mid] = time.time()

    def spin_for(self, sec):
        end = time.time() + sec
        while time.time() < end and rclpy.ok():
            rclpy.spin_once(self, timeout_sec=0.05)

    def cam_to_robot(self, cam_mm):
        if self.A is not None:
            return self.A @ cam_mm + self.b
        return self.s * (self.R @ cam_mm) + self.t

    def get_marker_xy(self, mid, n=10):
        samples = []
        for _ in range(n * 2):
            self.spin_for(0.05)
            if self.cam[mid] is not None and (time.time() - self.stamp[mid]) < 1.0:
                samples.append(self.cam[mid].copy())
            if len(samples) >= n:
                break
        if len(samples) < 3:
            return None
        cam = np.mean(samples, axis=0)
        rob = self.cam_to_robot(cam)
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
            print(f"  Goal拒否: {pose}")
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
        sid, did = self.a.source_id, self.a.dest_id
        print(f"\n[{self._mode}] 較正読込OK")
        print(f"検出待ち: source ID={sid}, dest ID={did}…")
        # 両方検出されるまで少し待つ
        for _ in range(30):
            self.spin_for(0.1)
            if self.cam[sid] is not None and self.cam[did] is not None:
                break
        if self.cam[sid] is None:
            print(f"★source ID={sid} 未検出"); return
        if self.cam[did] is None:
            print(f"★dest   ID={did} 未検出"); return

        src_rob = self.get_marker_xy(sid)
        dst_rob = self.get_marker_xy(did)
        if src_rob is None or dst_rob is None:
            print("★検出が安定しません"); return

        sx = float(src_rob[0]) + self.a.dx
        sy = float(src_rob[1]) + self.a.dy
        dx = float(dst_rob[0]) + self.a.dx
        dy = float(dst_rob[1]) + self.a.dy
        hover = self.a.hover
        pick_z = self.a.pick_z - self.a.press
        place_z = self.a.place_z

        print("\n==== Pick & Place 計画 ====")
        print(f"  source ID{sid} XY=({src_rob[0]:.1f}, {src_rob[1]:.1f}) -> 補正後({sx:.1f}, {sy:.1f})")
        print(f"  dest   ID{did} XY=({dst_rob[0]:.1f}, {dst_rob[1]:.1f}) -> 補正後({dx:.1f}, {dy:.1f})")
        print(f"  hover={hover}  pick_z={pick_z} (接触{self.a.pick_z} 押込{self.a.press})  place_z={place_z}")
        print(f"  オフセット補正 dx={self.a.dx} dy={self.a.dy}")
        ans = input("実行しますか? [Enter=実行 / q=中止]: ").strip().lower()
        if ans == 'q':
            print("中止しました。"); return

        print("\n[1] source 真上へ移動")
        if not self.move([sx, sy, hover, 0.0]): return
        print("[2] 降下")
        if not self.move([sx, sy, pick_z, 0.0], vel=0.15, acc=0.15): return
        print("[3] 吸盤ON")
        self.suction(True); self.spin_for(0.8)
        print("[4] 持ち上げ")
        if not self.move([sx, sy, hover, 0.0]): return
        print("[5] dest 真上へ移動")
        if not self.move([dx, dy, hover, 0.0]): return
        if abs(place_z - hover) > 1:
            print(f"[5b] 離す高さへ降下 z={place_z}")
            self.move([dx, dy, place_z, 0.0], vel=0.2, acc=0.2)
        print("[6] 吸盤OFF (離す)")
        self.suction(False); self.spin_for(0.8)
        print("[7] 上昇")
        self.move([dx, dy, hover, 0.0])
        print("\n完了。Enterで終了。")
        input("")


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--source-id', type=int, default=2, help='ピック対象のマーカーID')
    p.add_argument('--dest-id', type=int, default=3, help='置き場のマーカーID')
    p.add_argument('--pick-z', type=float, default=-15.0)
    p.add_argument('--press', type=float, default=2.0)
    p.add_argument('--place-z', type=float, default=50.0,
                   help='置く時のZ[mm]。hoverと同じなら降下なしで放す')
    p.add_argument('--hover', type=float, default=50.0)
    p.add_argument('--dx', type=float, default=0.0, help='X補正[mm]')
    p.add_argument('--dy', type=float, default=0.0, help='Y補正[mm]')
    p.add_argument('--vel', type=float, default=0.2)
    p.add_argument('--acc', type=float, default=0.2)
    args, ros_args = p.parse_known_args()

    rclpy.init(args=ros_args)
    try:
        node = PickAndPlace(args)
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
