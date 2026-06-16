"""ArUcoマーカー画像を生成して保存する小さなユーティリティ。

使い方:
    ros2 run dobot_vision make_marker            # ID=0 を ~/aruco_0.png に出力
    ros2 run dobot_vision make_marker --id 5 --size 800 --out /tmp/m5.png
印刷してロボットの作業範囲に置いてください（推奨実寸 40-60mm 角）。
"""
import argparse
import os
import cv2


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--id', type=int, default=0, help='マーカーID (0-49)')
    parser.add_argument('--size', type=int, default=800, help='画像の一辺[px]')
    parser.add_argument('--out', type=str, default='', help='出力パス')
    args, _ = parser.parse_known_args()

    out = args.out or os.path.expanduser(f'~/aruco_{args.id}.png')
    aruco_dict = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    img = cv2.aruco.generateImageMarker(aruco_dict, args.id, args.size)
    # 白い余白を付けて検出しやすくする
    border = args.size // 8
    img = cv2.copyMakeBorder(img, border, border, border, border,
                             cv2.BORDER_CONSTANT, value=255)
    cv2.imwrite(out, img)
    print(f"保存しました: {out}  (DICT_4X4_50, ID={args.id})")
    print("印刷後、白い余白も残したまま使うと検出が安定します。")


if __name__ == '__main__':
    main()
