"""RealSense D435i で ArUco マーカーを検出し、カメラ座標系での 3D 位置を求める。

検出方式: solvePnP (マーカーの4隅 + 実寸 + カメラ内部パラメータ)
  - 中心1ピクセル深度より圧倒的に正確・ロバスト
  - 必須: --marker-size [mm]  (黒枠の一辺の長さ)

publish: /aruco/marker_point (PointStamped, 単位 m)
座標系 (カメラ光学フレーム): X右, Y下, Z前(奥行き)
"""
import argparse
import numpy as np
import cv2
import pyrealsense2 as rs

import rclpy
from rclpy.node import Node
from geometry_msgs.msg import PointStamped


class ArucoDetector(Node):
    def __init__(self, target_id, display, marker_size_mm, sizes_map):
        super().__init__('aruco_detector')
        self.target_id = target_id
        self.display = display
        self.default_size = marker_size_mm / 1000.0   # m
        self.sizes = {int(k): float(v) / 1000.0 for k, v in sizes_map.items()}  # id -> m

        # 互換のための単一トピック（target_id優先 / 無ければ最後に検出したID）
        self.pub = self.create_publisher(PointStamped, '/aruco/marker_point', 10)
        # IDごとに専用トピック /aruco/marker_<id>。最初に検出した時に作成。
        self.per_id_pubs = {}

        # --- RealSense (カラーのみで十分。深度は不要) ---
        self.pipeline = rs.pipeline()
        config = rs.config()
        config.enable_stream(rs.stream.color, 640, 480, rs.format.bgr8, 30)
        profile = self.pipeline.start(config)

        color_stream = profile.get_stream(rs.stream.color)
        self.intr = color_stream.as_video_stream_profile().get_intrinsics()
        # カメラ行列 + 歪み係数
        self.K = np.array([[self.intr.fx, 0.0,           self.intr.ppx],
                           [0.0,           self.intr.fy, self.intr.ppy],
                           [0.0,           0.0,           1.0]], dtype=np.float64)
        self.dist = np.array(self.intr.coeffs, dtype=np.float64)  # 5要素
        self.get_logger().info(
            f"intrinsics: fx={self.intr.fx:.1f} fy={self.intr.fy:.1f} "
            f"cx={self.intr.ppx:.1f} cy={self.intr.ppy:.1f} dist={np.round(self.dist,4)}"
        )

        # IDごとに obj_pts を作る関数 (4隅, マーカー平面 z=0, 中心原点)
        # OpenCV ArUco の corner 順: 左上, 右上, 右下, 左下
        def make_obj_pts(size_m):
            s = size_m / 2.0
            return np.array([[-s,  s, 0], [ s,  s, 0],
                             [ s, -s, 0], [-s, -s, 0]], dtype=np.float64)
        self._make_obj_pts = make_obj_pts

        # ArUco
        self.aruco_dict = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
        params = cv2.aruco.DetectorParameters()
        self.detector = cv2.aruco.ArucoDetector(self.aruco_dict, params)

        self.timer = self.create_timer(0.033, self.process_frame)
        sz_str = ", ".join(f"ID{k}={v*1000:.0f}mm" for k, v in self.sizes.items()) or "(指定なし)"
        self.get_logger().info(
            f"検出開始 [solvePnP] target_id={'all' if target_id is None else target_id} "
            f"sizes: {sz_str} default={marker_size_mm}mm. Ctrl-C/q で終了。"
        )

    def process_frame(self):
        frames = self.pipeline.wait_for_frames()
        color_frame = frames.get_color_frame()
        if not color_frame:
            return
        color = np.asanyarray(color_frame.get_data())
        corners, ids, _ = self.detector.detectMarkers(color)

        if ids is not None:
            cv2.aruco.drawDetectedMarkers(color, corners, ids)
            for marker_corners, marker_id in zip(corners, ids.flatten()):
                if self.target_id is not None and marker_id != self.target_id:
                    continue
                img_pts = marker_corners.reshape(4, 2).astype(np.float64)
                size_m = self.sizes.get(int(marker_id), self.default_size)
                obj_pts = self._make_obj_pts(size_m)
                # 平面・正方形向け IPPE。解は2つ返り、誤差小さい方が rvec/tvec
                ok, rvec, tvec = cv2.solvePnP(
                    obj_pts, img_pts, self.K, self.dist,
                    flags=cv2.SOLVEPNP_IPPE_SQUARE
                )
                if not ok:
                    continue
                pt = tvec.flatten()    # (m): カメラ座標系のマーカー中心
                self.publish_point(pt, marker_id)

                if self.display:
                    cv2.drawFrameAxes(color, self.K, self.dist, rvec, tvec,
                                      size_m * 0.5)
                    cx, cy = int(img_pts[:, 0].mean()), int(img_pts[:, 1].mean())
                    label = f"ID{marker_id} X{pt[0]*1000:.0f} Y{pt[1]*1000:.0f} Z{pt[2]*1000:.0f}mm"
                    cv2.putText(color, label, (cx + 8, cy),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 2)

        if self.display:
            cv2.imshow('ArUco solvePnP (RealSense D435i)', color)
            if cv2.waitKey(1) & 0xFF == ord('q'):
                rclpy.shutdown()

    def publish_point(self, pt, marker_id):
        msg = PointStamped()
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.header.frame_id = 'camera_color_optical_frame'
        msg.point.x, msg.point.y, msg.point.z = float(pt[0]), float(pt[1]), float(pt[2])
        # 互換: target_id一致(または未指定)なら /aruco/marker_point にも流す
        if self.target_id is None or int(marker_id) == int(self.target_id):
            self.pub.publish(msg)
        # ID別: /aruco/marker_<id>
        mid = int(marker_id)
        if mid not in self.per_id_pubs:
            self.per_id_pubs[mid] = self.create_publisher(
                PointStamped, f'/aruco/marker_{mid}', 10)
        self.per_id_pubs[mid].publish(msg)
        self.get_logger().info(
            f"ID{marker_id}: cam(mm) X={pt[0]*1000:.1f} Y={pt[1]*1000:.1f} Z={pt[2]*1000:.1f}",
            throttle_duration_sec=0.5,
        )

    def destroy_node(self):
        try:
            self.pipeline.stop()
        except Exception:
            pass
        cv2.destroyAllWindows()
        super().destroy_node()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--id', type=int, default=None,
                        help='追跡するマーカーID。省略で全ID')
    parser.add_argument('--marker-size', type=float, default=40.0,
                        help='マーカー黒枠の一辺の実寸[mm] (デフォルト)。')
    parser.add_argument('--sizes', type=str, default='',
                        help='IDごとの実寸 "id:mm,id:mm" 例: "0:40,2:16"')
    parser.add_argument('--no-display', action='store_true',
                        help='OpenCVウィンドウを出さない')
    args, ros_args = parser.parse_known_args()

    sizes_map = {}
    if args.sizes:
        for pair in args.sizes.split(','):
            k, v = pair.split(':')
            sizes_map[int(k.strip())] = float(v.strip())

    rclpy.init(args=ros_args)
    node = ArucoDetector(target_id=args.id, display=not args.no_display,
                         marker_size_mm=args.marker_size,
                         sizes_map=sizes_map)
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
