"""ハンドアイ較正: カメラ座標 -> ロボット座標 の剛体変換を求める。

前提:
  - 別ターミナルで `ros2 run dobot_vision aruco_detector --id 0` を起動済み
    (=> /aruco/marker_point が配信されている)
  - dobot のコントロールスタック起動済み (=> /dobot_pose_raw が配信されている)
  - ArUco マーカーをロボット先端に貼り付け、カメラから見える状態
  - エンドエフェクタ回転 R は 0 のまま動かす(マーカーの向きを一定に保つ)

手順:
  1. move_gui か action でロボットを或る位置へ動かす
  2. マーカーがカメラに写っているのを確認
  3. このスクリプトの端末で Enter -> 1ペア記録
  4. ロボットを別の位置へ。Z(高さ)も2種類以上変えるとよい
  5. 6点以上集めたら 's' + Enter で計算・保存

出力: ~/.dobot_handeye.npz  (R, t, 統計)
"""
import os
import sys
import select
import numpy as np

import rclpy
from rclpy.node import Node
from geometry_msgs.msg import PointStamped
from std_msgs.msg import Float64MultiArray

SAVE_PATH = os.path.expanduser('~/.dobot_handeye.npz')


def umeyama_rigid(src, dst):
    """src (N,3) -> dst (N,3) の剛体変換 (R,t) を最小二乗で求める。
    dst ≈ (R @ src.T).T + t を満たす R(3x3), t(3,) を返す (スケール無し)。
    """
    src = np.asarray(src, dtype=float)
    dst = np.asarray(dst, dtype=float)
    mu_s = src.mean(axis=0)
    mu_d = dst.mean(axis=0)
    S = src - mu_s
    D = dst - mu_d
    H = S.T @ D
    U, _, Vt = np.linalg.svd(H)
    d = np.sign(np.linalg.det(Vt.T @ U.T))
    Dm = np.diag([1.0, 1.0, d])
    R = Vt.T @ Dm @ U.T
    t = mu_d - R @ mu_s
    return R, t


class CalibNode(Node):
    def __init__(self):
        super().__init__('handeye_calibrate')
        self.cam = None   # 最新のカメラ点 (m) -> mm に変換して保持
        self.rob = None   # 最新のロボット点 (mm)

        self.create_subscription(PointStamped, '/aruco/marker_point',
                                 self._cam_cb, 10)
        self.create_subscription(Float64MultiArray, '/dobot_pose_raw',
                                 self._rob_cb, 10)

        self.cam_samples = []
        self.rob_samples = []
        self.timer = self.create_timer(0.1, self._loop)
        self._print_help()

    def _print_help(self):
        print("\n==== ハンドアイ較正 ====")
        print("  Enter        : 現在のカメラ/ロボット位置を1ペア記録")
        print("  s + Enter    : 計算して保存 (6点以上推奨)")
        print("  d + Enter    : 直近の記録を1つ削除")
        print("  q + Enter    : 保存せず終了")
        print("  ※ ロボットは move_gui 等で動かしてから記録してください\n")

    def _cam_cb(self, msg):
        self.cam = np.array([msg.point.x, msg.point.y, msg.point.z]) * 1000.0  # m->mm

    def _rob_cb(self, msg):
        # /dobot_pose_raw の位置はメートル単位。mm に変換。
        if len(msg.data) >= 3:
            self.rob = np.array([msg.data[0], msg.data[1], msg.data[2]]) * 1000.0

    def _loop(self):
        # 標準入力を非ブロッキングで確認
        dr, _, _ = select.select([sys.stdin], [], [], 0)
        if not dr:
            return
        line = sys.stdin.readline().strip().lower()

        if line == '':
            self._capture()
        elif line == 's':
            self._solve_and_save()
        elif line == 'd':
            if self.cam_samples:
                self.cam_samples.pop()
                self.rob_samples.pop()
                print(f"直近を削除。現在 {len(self.cam_samples)} 点")
        elif line == 'q':
            print("保存せず終了します。")
            rclpy.shutdown()

    def _capture(self):
        if self.cam is None or self.rob is None:
            print("!! まだカメラorロボットの値を受信していません。"
                  "検出ウィンドウにマーカーが写っているか確認。")
            return
        self.cam_samples.append(self.cam.copy())
        self.rob_samples.append(self.rob.copy())
        n = len(self.cam_samples)
        print(f"[{n}] 記録  cam(mm)={np.round(self.cam,1)}  "
              f"robot(mm)={np.round(self.rob,1)}")
        if n >= 6:
            print("    6点以上集まりました。Z高さを2種以上変えていれば 's' で計算OK")

    def _solve_and_save(self):
        n = len(self.cam_samples)
        if n < 4:
            print(f"!! 点が足りません ({n}/最低4)。もっと記録してください。")
            return
        src = np.array(self.cam_samples)
        dst = np.array(self.rob_samples)
        R, t = umeyama_rigid(src, dst)

        # 残差(誤差)評価
        pred = (R @ src.T).T + t
        err = np.linalg.norm(pred - dst, axis=1)
        print("\n==== 較正結果 ====")
        print("R =\n", np.round(R, 4))
        print("t (mm) =", np.round(t, 2))
        print(f"残差: 平均 {err.mean():.2f}mm  最大 {err.max():.2f}mm  ({n}点)")
        if err.mean() > 10:
            print("⚠ 平均誤差が大きめです。点のばらつき/Z変化を増やすと改善します。")

        np.savez(SAVE_PATH, R=R, t=t, mean_err=err.mean(),
                 cam=src, rob=dst)
        print(f"保存しました: {SAVE_PATH}")
        print("=> 次は goto_marker でマーカー上にアームを動かせます。\n")


def main():
    rclpy.init()
    node = CalibNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
