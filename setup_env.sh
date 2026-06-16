#!/bin/bash
# Dobot Magician + RealSense D435i 環境構築スクリプト
# 前提: ROS2 Humble インストール済み・インターネット接続済み
set -e

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
step() { echo -e "\n${GREEN}[${1}/${TOTAL}] ${2}${NC}"; }
warn() { echo -e "${YELLOW}⚠ ${1}${NC}"; }
TOTAL=6

# ROS2 確認
if [ ! -f /opt/ros/humble/setup.bash ]; then
  echo -e "${RED}エラー: ROS2 Humble が見つかりません。先にインストールしてください。${NC}"
  exit 1
fi
source /opt/ros/humble/setup.bash

# ----------------------------------------
step 1 "Python ライブラリのインストール"
# ----------------------------------------
pip3 install 'setuptools==65.5.1' pyrealsense2 opencv-python numpy

# ----------------------------------------
step 2 "Intel RealSense ドライバのインストール"
# ----------------------------------------
sudo apt-key adv --keyserver keyserver.ubuntu.com \
  --recv-key F6E65AC044F831AC80A06380C8B3A55A6F3EFCD 2>/dev/null
sudo add-apt-repository -y \
  "deb https://librealsense.intel.com/Debian/apt-repo $(lsb_release -cs) main"
sudo apt update -qq
sudo apt install -y librealsense2-dkms librealsense2-utils librealsense2-dev

# ----------------------------------------
step 3 "ワークスペース作成・magician_ros2 取得"
# ----------------------------------------
mkdir -p ~/dobot_ws/src
cd ~/dobot_ws/src
if [ ! -d magician_ros2 ]; then
  git clone https://github.com/jkaniuka/magician_ros2.git
else
  warn "magician_ros2 はすでに存在します。スキップ"
fi
cd ~/dobot_ws
rosdep install --from-paths src --ignore-src -r -y

# ----------------------------------------
step 4 "launch ファイルのバグ修正"
# ----------------------------------------
python3 - << 'PYEOF'
import os, re

WS = os.path.expanduser('~/dobot_ws/src/magician_ros2')

# -- (A) dobot_magician_control_system.launch.py --
# 修正1: env= -> additional_env=  (5箇所)
# 修正2: port_arg を LaunchDescription に追加
path_main = os.path.join(WS, 'dobot_bringup/launch/dobot_magician_control_system.launch.py')
with open(path_main) as f:
    txt = f.read()

txt = txt.replace("env={'DOBOT_PORT': port}", "additional_env={'DOBOT_PORT': port}")

if 'port_arg,' not in txt:
    txt = txt.replace(
        'return LaunchDescription([',
        'return LaunchDescription([\n        port_arg,'
    )

with open(path_main, 'w') as f:
    f.write(txt)
print("  修正済み: dobot_magician_control_system.launch.py")

# -- (B) dobot_homing.launch.py --
path_homing = os.path.join(WS, 'dobot_homing/launch/dobot_homing.launch.py')
with open(path_homing) as f:
    txt = f.read()
txt = re.sub(r"\benv=\{", "additional_env={", txt)
with open(path_homing, 'w') as f:
    f.write(txt)
print("  修正済み: dobot_homing.launch.py")

# -- (C) dobot_PTP.launch.py --
path_ptp = os.path.join(WS, 'dobot_motion/launch/dobot_PTP.launch.py')
with open(path_ptp) as f:
    txt = f.read()
txt = re.sub(r"\benv=\{", "additional_env={", txt)
with open(path_ptp, 'w') as f:
    f.write(txt)
print("  修正済み: dobot_PTP.launch.py")
PYEOF

# ----------------------------------------
step 5 "ワークスペースのビルド"
# ----------------------------------------
cd ~/dobot_ws
colcon build --symlink-install

# bashrc に source を追加（重複しないよう確認）
SETUP_LINE="source ~/dobot_ws/install/setup.bash"
if ! grep -qF "$SETUP_LINE" ~/.bashrc; then
  echo "$SETUP_LINE" >> ~/.bashrc
fi

# ----------------------------------------
step 6 "シリアルポートのアクセス権設定"
# ----------------------------------------
sudo usermod -aG dialout "$USER"

# ----------------------------------------
echo -e "\n${GREEN}=============================="
echo -e " セットアップ完了！"
echo -e "==============================${NC}"
echo ""
echo "次のステップ:"
echo "  1. 一度ログアウトして再ログイン（dialout グループを有効化）"
echo "  2. Dobot を USB 接続し、ポートを確認:"
echo "       ls /dev/ttyACM*"
echo "  3. コントロールスタックを起動:"
echo "       export MAGICIAN_TOOL=suction_cup"
echo "       source ~/dobot_ws/install/setup.bash"
echo "       ros2 launch dobot_bringup dobot_magician_control_system.launch.py port:=/dev/ttyACM0"
