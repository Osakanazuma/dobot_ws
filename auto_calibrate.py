"""自動ハンドアイ較正。

ロボットを安全な複数姿勢へ自動で動かし、各点で
  - /dobot_pose_raw (ロボット座標 mm)
  - /aruco/marker_point (カメラ座標 m -> mm)
を記録して、剛体変換 (R,t): robot = R@cam + t を最小二乗で求め保存する。

前提: コントロールスタック起動済み(/PTP_action)・aruco_detector起動済み・
      ホーミング済み・先端にマーカーを貼りカメラから見える状態。

実行: source install/setup.bash してから  python3 auto_calibrate.py
"""
import os
import time
import numpy as np

import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient
from geometry_msgs.msg import PointStamped
from std_msgs.msg import Float64MultiArray
from dobot_msgs.action import PointToPoint

SAVE_PATH = os.path.expanduser('~/.dobot_handeye.npz')

# 較正で巡回する姿勢 [X, Y, Z, R] (mm, deg)。作業範囲内・R=0固定。
# 中心 ~ (210,0) 付近、XYを広めに振り、高さZを3段でピック高さ寄りも含める。
# 届かない姿勢は実行時に自動スキップされる。
CENTER_X, CENTER_Y = 210.0, 0.0
XY_OFFSETS = [(0, 0), (60, 0), (-60, 0), (0, 60), (0, -60),
              (45, 45), (45, -45), (-45, 45), (-45, -45),
              (30, 0), (-30, 0), (0, 30), (0, -30)]
Z_LEVELS = [80.0, 30.0, -10.0]   # ピック高さ(≈-15)寄りも含めて外挿を減らす
VEL = 0.2
ACC = 0.2
USE_SCALE = True   # 相似変換(回転+スケール+並進)。深度の倍率誤差を補正


def build_poses():
    poses = []
    for z in Z_LEVELS:
        for dx, dy in XY_OFFSETS:
            poses.append([CENTER_X + dx, CENTER_Y + dy, z, 0.0])
    return poses


def umeyama(src, dst, with_scale=True):
    """src(N,3)->dst(N,3): dst ≈ s*R@src + t。 (R, t, s) を返す。"""
    src = np.asarray(src, float); dst = np.asarray(dst, float)
    n = src.shape[0]
    mu_s, mu_d = src.mean(0), dst.mean(0)
    Xs, Xd = src - mu_s, dst - mu_d
    Sigma = (Xd.T @ Xs) / n          # cross-cov (dst,src)
    U, D, Vt = np.linalg.svd(Sigma)
    S = np.eye(3)
    if np.linalg.det(U) * np.linalg.det(Vt) < 0:
        S[2, 2] = -1
    R = U @ S @ Vt
    if with_scale:
        var_s = (Xs ** 2).sum() / n
        s = float(np.trace(np.diag(D) @ S) / var_s)
    else:
        s = 1.0
    t = mu_d - s * R @ mu_s
    return R, t, s


def fit_affine(src, dst):
    """src(N,3)->dst(N,3): dst ≈ A@src + b。最小二乗で (A, b) を返す。
    剛体/相似と違い、軸ごとの倍率や軽い歪みも吸収する。"""
    src = np.asarray(src, float); dst = np.asarray(dst, float)
    N = src.shape[0]
    X = np.hstack([src, np.ones((N, 1))])           # (N,4)
    # M = [A | b] (3x4),  Y = X @ M.T となるので M = (pinv(X) @ Y).T
    M = (np.linalg.pinv(X) @ dst).T                  # (3,4)
    A = M[:, :3]
    b = M[:, 3]
    return A, b


class AutoCalib(Node):
    def __init__(self):
        super().__init__('auto_calibrate')
        self.cam = None
        self.cam_stamp = 0.0
        self.rob = None
        self.create_subscription(PointStamped, '/aruco/marker_point', self._cam_cb, 10)
        self.create_subscription(Float64MultiArray, '/dobot_pose_raw', self._rob_cb, 10)
        self._client = ActionClient(self, PointToPoint, 'PTP_action')

    def _cam_cb(self, msg):
        self.cam = np.array([msg.point.x, msg.point.y, msg.point.z]) * 1000.0
        self.cam_stamp = time.time()

    def _rob_cb(self, msg):
        # /dobot_pose_raw の位置はメートル単位 (driver値/1000)。mm に戻す。
        if len(msg.data) >= 3:
            self.rob = np.array([msg.data[0], msg.data[1], msg.data[2]]) * 1000.0

    def spin_for(self, sec):
        end = time.time() + sec
        while time.time() < end and rclpy.ok():
            rclpy.spin_once(self, timeout_sec=0.05)

    def move_to(self, pose):
        if not self._client.wait_for_server(timeout_sec=5.0):
            raise RuntimeError("PTP_action サーバ未検出")
        goal = PointToPoint.Goal()
        goal.target_pose = pose
        goal.motion_type = 1
        goal.velocity_ratio = VEL
        goal.acceleration_ratio = ACC
        send_future = self._client.send_goal_async(goal)
        rclpy.spin_until_future_complete(self, send_future)
        gh = send_future.result()
        if not gh.accepted:
            return False
        res_future = gh.get_result_async()
        rclpy.spin_until_future_complete(self, res_future, timeout_sec=30.0)
        return True

    def capture(self, n=10):
        """静定後、マーカーをn回平均。検出が新鮮(直近1s)でなければNone。"""
        samples = []
        for _ in range(n):
            self.spin_for(0.1)
            if self.cam is not None and (time.time() - self.cam_stamp) < 1.0:
                samples.append(self.cam.copy())
        if len(samples) < n // 2:
            return None, None
        cam_avg = np.mean(samples, axis=0)
        rob = self.rob.copy() if self.rob is not None else None
        return cam_avg, rob

    def run(self):
        poses = build_poses()
        print(f"較正開始: {len(poses)} 姿勢を巡回します（vel={VEL}）")
        cam_list, rob_list = [], []
        for i, pose in enumerate(poses, 1):
            print(f"\n[{i}/{len(poses)}] 移動 -> {pose[:3]}")
            ok = self.move_to(pose)
            if not ok:
                print("  Goal拒否(範囲外?)。スキップ")
                continue
            self.spin_for(1.0)  # 静定待ち
            cam, rob = self.capture()
            if cam is None or rob is None:
                print("  マーカー未検出 or ロボット未受信。スキップ")
                continue
            cam_list.append(cam); rob_list.append(rob)
            print(f"  記録 cam(mm)={np.round(cam,1)} robot(mm)={np.round(rob,1)}")

        n = len(cam_list)
        print(f"\n有効データ {n} 点")
        if n < 4:
            print("点が足りません。カメラの画角・マーカー貼付位置を見直してください。")
            return
        src = np.array(cam_list); dst = np.array(rob_list)

        # --- (1) 相似変換 (回転+一様スケール+並進) ---
        R, t, s = umeyama(src, dst, with_scale=USE_SCALE)
        pred_sim = (s * (R @ src.T)).T + t
        err_sim = np.linalg.norm(pred_sim - dst, axis=1)

        # --- (2) アフィン変換 (3x3 + 3) ---
        A, b = fit_affine(src, dst)
        pred_aff = (A @ src.T).T + b
        err_aff = np.linalg.norm(pred_aff - dst, axis=1)

        print("\n==== 較正結果 ====")
        print(f"  相似(R,t,s): 平均 {err_sim.mean():.2f}mm 最大 {err_sim.max():.2f}mm (s={s:.4f})")
        print(f"  アフィン(A,b): 平均 {err_aff.mean():.2f}mm 最大 {err_aff.max():.2f}mm  ← 採用")
        print(f"\nA =\n{np.round(A, 4)}\nb(mm)= {np.round(b, 2)}")
        print(f"XY範囲: X[{dst[:,0].min():.0f},{dst[:,0].max():.0f}] "
              f"Y[{dst[:,1].min():.0f},{dst[:,1].max():.0f}] "
              f"Z[{dst[:,2].min():.0f},{dst[:,2].max():.0f}] ({n}点)")
        # 改善率
        if err_sim.mean() > 0:
            imp = (1 - err_aff.mean() / err_sim.mean()) * 100
            print(f"アフィンによる改善: {imp:+.1f}%")
        np.savez(SAVE_PATH, R=R, t=t, s=s, A=A, b=b,
                 mean_err=err_aff.mean(),
                 mean_err_sim=err_sim.mean(),
                 cam=src, rob=dst)
        print(f"保存: {SAVE_PATH}")
        if err_aff.mean() > 10:
            print("⚠ 誤差まだ大。マーカーの平坦さ・固定・カメラ画角・照明を見直すと改善")


def main():
    rclpy.init()
    node = AutoCalib()
    # 最初の受信を待つ
    print("トピック受信待ち…")
    node.spin_for(2.0)
    if node.rob is None:
        print("!! /dobot_pose_raw を受信できません。コントロールスタックを確認。")
    if node.cam is None:
        print("!! /aruco/marker_point を受信できません。aruco_detectorとマーカー検出を確認。")
    if node.rob is None or node.cam is None:
        node.destroy_node(); rclpy.shutdown(); return
    print(f"OK 現在 robot={np.round(node.rob,1)} cam(mm)={np.round(node.cam,1)}")
    try:
        node.run()
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
