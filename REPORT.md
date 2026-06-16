# ROS 2 Humble × Dobot Magician × RealSense D435i  
## カメラ視覚誘導 Pick & Place 構築レポート

**環境**: Ubuntu 22.04 / ROS 2 Humble / Intel RealSense D435i / Dobot Magician  
**目標**: ArUco マーカーをカメラで検出し、ロボットアームで物体をピック&プレイス  

---

## 目次

1. [必要なもの](#1-必要なもの)
2. [ROS 2 Humble のインストール](#2-ros-2-humble-のインストール)
3. [ワークスペースの作成と magician_ros2 のセットアップ](#3-ワークスペースの作成と-magician_ros2-のセットアップ)
4. [Dobot Magician の接続と起動](#4-dobot-magician-の接続と起動)
5. [RViz での動作確認](#5-rviz-での動作確認)
6. [Intel RealSense D435i のセットアップ](#6-intel-realsense-d435i-のセットアップ)
7. [dobot_vision パッケージの作成](#7-dobot_vision-パッケージの作成)
8. [ArUco マーカーの準備と検出](#8-aruco-マーカーの準備と検出)
9. [ハンドアイ較正（自動）](#9-ハンドアイ較正自動)
10. [マーカー真上への移動確認](#10-マーカー真上への移動確認)
11. [吸盤の取り付けと動作確認](#11-吸盤の取り付けと動作確認)
12. [ピック動作（1マーカー）](#12-ピック動作1マーカー)
13. [Pick & Place（2マーカー間搬送）](#13-pick--place2マーカー間搬送)
14. [トラブルシューティング集](#14-トラブルシューティング集)
15. [各ノードの起動コマンド早見表](#15-各ノードの起動コマンド早見表)

---

## 1. 必要なもの

### ハードウェア

| 機材 | 用途 |
|------|------|
| Dobot Magician | ロボットアーム本体 |
| 吸盤エンドエフェクタ | 物体をつかむ |
| Intel RealSense D435i | ArUco マーカー検出用カメラ |
| USB-A ケーブル（Dobot 付属） | ロボット接続 |
| USB-A ケーブル or USB-C | RealSense 接続 |
| PC（Ubuntu 22.04） | 開発・実行環境 |
| ArUco マーカー印刷物 | ID 0（先端貼付用）・ID 2, 3（対象物）|
| 台（かさ上げ用） | 物体をZ=-15mm 程度まで持ち上げる |

### ソフトウェア前提

- Ubuntu 22.04 LTS（デスクトップ版）
- インターネット接続
- `sudo` 権限

---

## 2. ROS 2 Humble のインストール

```bash
# ロケール設定
sudo apt update && sudo apt install -y locales
sudo locale-gen en_US en_US.UTF-8
sudo update-locale LC_ALL=en_US.UTF-8 LANG=en_US.UTF-8
export LANG=en_US.UTF-8

# ROS 2 リポジトリ追加
sudo apt install -y software-properties-common curl
sudo add-apt-repository universe
sudo curl -sSL https://raw.githubusercontent.com/ros/rosdistro/master/ros.key \
  -o /usr/share/keyrings/ros-archive-keyring.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/ros-archive-keyring.gpg] \
  http://packages.ros.org/ros2/ubuntu $(. /etc/os-release && echo $UBUNTU_CODENAME) main" \
  | sudo tee /etc/apt/sources.list.d/ros2.list > /dev/null

# ROS 2 Humble インストール
sudo apt update
sudo apt install -y ros-humble-desktop

# 追加ツール
sudo apt install -y python3-colcon-common-extensions python3-rosdep python3-vcstool
sudo rosdep init && rosdep update

# bashrc に追記
echo "source /opt/ros/humble/setup.bash" >> ~/.bashrc
source ~/.bashrc
```

### setuptools バージョンを固定する（重要）

ROS 2 Humble の Python パッケージは `setuptools==65.5.1` が必要です。  
70 以上では `egg-link` が廃止され、`colcon build` 後にパッケージが見つからなくなります。

```bash
pip3 install 'setuptools==65.5.1'
```

---

## 3. ワークスペースの作成と magician_ros2 のセットアップ

```bash
mkdir -p ~/dobot_ws/src
cd ~/dobot_ws/src

# magician_ros2 (jkaniuka 版) をクローン
git clone https://github.com/jkaniuka/magician_ros2.git

cd ~/dobot_ws
rosdep install --from-paths src --ignore-src -r -y

colcon build --symlink-install
source install/setup.bash
```

> **ポイント**: `colcon build` はワークスペースルート (`~/dobot_ws`) で実行します。

### launch ファイルの修正（必須）

デフォルトの launch ファイルは `env={}` で全環境変数を上書きするため PYTHONPATH が消えて  
パッケージが見つからなくなります。`additional_env={}` に変更する必要があります。

**修正対象**: `src/magician_ros2/dobot_bringup/launch/dobot_magician_control_system.launch.py`

5 箇所ある `env={'DOBOT_PORT': port}` を **すべて** `additional_env={'DOBOT_PORT': port}` に変更します。

```python
# 変更前（悪い例）
tool_null = Node(
    ...
    env={'DOBOT_PORT': port},
    ...
)

# 変更後（正しい）
tool_null = Node(
    ...
    additional_env={'DOBOT_PORT': port},
    ...
)
```

`port_arg` を `LaunchDescription` の **return リストの先頭** に追加することも確認してください：

```python
return LaunchDescription([
    port_arg,   # ← これがないと "launch configuration 'port' does not exist" エラー
    tool_null_event,
    ...
])
```

**`dobot_homing/launch/dobot_homing.launch.py`** と  
**`dobot_motion/launch/dobot_PTP.launch.py`** も同様に `env=` → `additional_env=` に変更します。

修正後に再ビルドします：

```bash
cd ~/dobot_ws && colcon build --symlink-install
source install/setup.bash
```

---

## 4. Dobot Magician の接続と起動

### USB ポートの確認

Dobot Magician を USB 接続したあと、ポートを確認します。

```bash
# USB デバイスを確認
lsusb
# "QinHeng Electronics" または "Silicon Labs" が見えればOK

# ポートを確認
ls /dev/ttyACM* /dev/ttyUSB* 2>/dev/null
```

> **注意**: CH340 チップ搭載の Dobot は `/dev/ttyACM0` になります（`/dev/ttyUSB0` ではありません）。

```bash
# シリアルポートへのアクセス権を付与（1回だけ実行、再ログイン必要）
sudo usermod -aG dialout $USER
```

再ログインして有効化します。

### コントロールスタックの起動

吸盤エンドエフェクタを使う場合：

```bash
# 環境変数を設定してから起動
export MAGICIAN_TOOL=suction_cup
source ~/dobot_ws/install/setup.bash

ros2 launch dobot_bringup dobot_magician_control_system.launch.py port:=/dev/ttyACM0
```

起動後、約 18 秒でホーミング（原点復帰）が完了します。  
ログに `Dobot Magician control stack has been launched correctly` が出ればOK。

---

## 5. RViz での動作確認

別ターミナルで RViz を起動して、ロボットの 3D モデルを表示できます：

```bash
source ~/dobot_ws/install/setup.bash
ros2 launch dobot_description display.launch.py
```

> xacro がエラーになる場合：`sudo apt install -y ros-humble-xacro`

---

## 6. Intel RealSense D435i のセットアップ

### librealsense のインストール

```bash
# Intel の公式リポジトリを追加
sudo apt-key adv --keyserver keyserver.ubuntu.com --recv-key \
  F6E65AC044F831AC80A06380C8B3A55A6F3EFCD
sudo add-apt-repository "deb https://librealsense.intel.com/Debian/apt-repo \
  $(lsb_release -cs) main" -u

sudo apt install -y librealsense2-dkms librealsense2-utils librealsense2-dev
```

### Python バインディング

```bash
pip3 install pyrealsense2
```

### 動作確認

```bash
# カメラを接続して確認
realsense-viewer
```

GUI が起動してカラー・深度ストリームが表示されれば OK です。

---

## 7. dobot_vision パッケージの作成

```bash
cd ~/dobot_ws/src

# ament_python パッケージを作成
ros2 pkg create dobot_vision --build-type ament_python --dependencies rclpy geometry_msgs

# 必要な Python ライブラリ
pip3 install opencv-python numpy
```

**ディレクトリ構成**:

```
src/dobot_vision/
├── package.xml
├── setup.py
├── setup.cfg
└── dobot_vision/
    ├── __init__.py
    ├── make_marker.py      # ArUco マーカー画像の生成
    ├── aruco_detector.py   # カメラ検出ノード
    ├── calibrate.py        # ハンドアイ較正（手動）
    ├── goto_marker.py      # マーカー真上へ移動
    ├── pick_marker.py      # 1マーカーをピック
    └── pick_and_place.py   # 2マーカー間 Pick & Place
```

**setup.py** のエントリーポイント：

```python
entry_points={
    'console_scripts': [
        'aruco_detector = dobot_vision.aruco_detector:main',
        'make_marker    = dobot_vision.make_marker:main',
        'calibrate      = dobot_vision.calibrate:main',
        'goto_marker    = dobot_vision.goto_marker:main',
        'pick_marker    = dobot_vision.pick_marker:main',
        'pick_and_place = dobot_vision.pick_and_place:main',
    ],
},
```

ビルド：

```bash
cd ~/dobot_ws && colcon build --symlink-install
source install/setup.bash
```

---

## 8. ArUco マーカーの準備と検出

### マーカーを生成する

```bash
ros2 run dobot_vision make_marker
```

`DICT_4X4_50` の ID 0〜3 などの画像が生成されます。

### マーカーを印刷・準備する

| 用途 | ID | 推奨サイズ |
|------|----|-----------|
| アーム先端（較正用） | 0 | 40mm（黒枠の一辺） |
| ピック対象（箱など） | 2 | 16mm |
| 置き場所 | 3 | 16mm |

> **ポイント**: 数値はマーカーの**黒い枠の一辺**のミリ数です。白い余白は含めません。

先端用（ID 0）はアーム先端の吸盤側面など平らな面に貼ります。  
カメラから 40〜60cm の距離でよく見える位置に設置します。

### 検出ノードを起動する

```bash
# 全 ID を検出（ID ごとにサイズを指定）
ros2 run dobot_vision aruco_detector \
  --sizes "0:40,2:16,3:16"
```

OpenCV ウィンドウが開き、検出されたマーカーに緑枠と 3D 軸（赤・緑・青）が表示されます。

ログに以下のような出力が出れば正常に検出できています：

```
[aruco_detector]: ID0: cam(mm) X=-85.1 Y=50.3 Z=449.2
```

座標は**カメラ光学フレーム**の XYZ（単位 m でパブリッシュ、ログ表示は mm）です。

### 検出の仕組み（solvePnP）

このプロジェクトでは深度ストリームを使わず、**solvePnP（IPPE_SQUARE）** でマーカーの 3D 位置を求めています。

- マーカーの 4 隅の 2D 座標（画像上）
- マーカーの実寸（`--sizes` で指定）
- カメラの内部パラメータ（RealSense SDK から自動取得）

これらから高精度な 3D 位置を計算します。深度カメラの距離計測誤差の影響を受けません。

---

## 9. ハンドアイ較正（自動）

カメラ座標系とロボット座標系の対応関係を求めます。

### 準備

1. コントロールスタック起動済み
2. 検出ノード起動済み（先端マーカー ID 0 が検出されている）
3. ロボットがホーミング済み

### 自動較正を実行する

```bash
cd ~/dobot_ws
source install/setup.bash
python3 auto_calibrate.py
```

スクリプトが 39 姿勢を自動巡回し、各点で

- ロボット座標 `/dobot_pose_raw`（→ mm に変換）
- カメラ座標 `/aruco/marker_point`（→ mm に変換）

のペアを記録します。最後に 2 種の変換を計算・比較します。

```
==== 較正結果 ====
  相似(R,t,s): 平均  3.54mm 最大  7.12mm (s=0.8123)
  アフィン(A,b): 平均  2.59mm 最大  5.43mm  ← 採用
アフィンによる改善: +26.8%
保存: /root/.dobot_handeye.npz
```

### 較正の仕組み

**相似変換**（Umeyama法）は「回転 + 一様スケール + 並進」を求めます。  
RealSense の深度スケール誤差（典型的に s ≈ 0.81）が吸収しきれないため精度が落ちます。

**アフィン変換**は「3x3 行列 + 並進」で軸ごとの倍率誤差も吸収できるため、  
このプロジェクトでは常にアフィン変換を採用しています（20〜80% 改善）。

較正データは `~/.dobot_handeye.npz` に保存されます。

```python
# 自動較正スクリプトの核心部分（fit_affine）
def fit_affine(src, dst):
    N = src.shape[0]
    X = np.hstack([src, np.ones((N, 1))])   # (N, 4)
    M = (np.linalg.pinv(X) @ dst).T          # (3, 4)
    A = M[:, :3]   # 3x3 変換行列
    b = M[:, 3]    # 並進ベクトル
    return A, b
```

### 重要な単位の注意点

`/dobot_pose_raw` トピックの位置は**メートル単位**で配信されます（ドライバが mm ÷ 1000 を行う）。  
一方、PTP アクションの `target_pose` は**ミリメートル**です。

較正スクリプトでは `msg.data[:3] * 1000.0` で mm に変換しています。

---

## 10. マーカー真上への移動確認

較正が完了したら、実際にマーカーの真上へアームが移動するか確認します。

```bash
# 先端マーカーを外してテスト用マーカーを机に置く
ros2 run dobot_vision goto_marker --z 50
```

ターミナルで **Enter** を押すたびに、カメラで検出したマーカーの真上（Z=50mm）へ移動します。

---

## 11. 吸盤の取り付けと動作確認

吸盤エンドエフェクタを取り付けて、吸盤の ON/OFF を確認します。

```bash
# 吸盤 ON
ros2 service call /dobot_suction_cup_service \
  dobot_msgs/srv/SuctionCupControl "{enable_suction: true}"

# 吸盤 OFF
ros2 service call /dobot_suction_cup_service \
  dobot_msgs/srv/SuctionCupControl "{enable_suction: false}"
```

> コントロールスタックを `MAGICIAN_TOOL=suction_cup` で起動している必要があります。

### ピック Z 高さの決め方

物体に実際に触れる Z 高さはセットアップによって異なります。  
**move_gui** などで手動ジョグして実測することを推奨します。

```bash
# GUI 起動（別途 PyQt5 が必要）
pip3 install PyQt5
ros2 run dobot_demos move_gui
```

現在位置が mm で表示されます。Z を少しずつ下げて吸盤が物体に触れる高さを記録してください。

> このプロジェクトでは台でかさ上げした箱を X≈167, Y≈2 に置いたとき **Z = -15 mm** で接触しました。

---

## 12. ピック動作（1マーカー）

1 つのマーカー（ID 2）を吸盤でピックします。

### 事前準備

1. コントロールスタック起動（`MAGICIAN_TOOL=suction_cup`）
2. 検出ノード起動（`--sizes "0:40,2:16"` または `2:16` のみで OK）
3. 先端マーカー（ID 0）を**外す**（ID 2 を検出したいため）
4. ID 2 マーカーを貼った箱を台の上に置く

```bash
# マーカー検出ノード（全 ID 検出、ID 別トピック配信）
ros2 run dobot_vision aruco_detector --sizes "2:16" &

# ピック実行
ros2 run dobot_vision pick_marker \
  --pick-z -15 \
  --hover 50 \
  --press 2 \
  --dx 50
```

### 引数の意味

| 引数 | 意味 | 調整タイミング |
|------|------|--------------|
| `--pick-z` | 吸盤が物体に触れる Z [mm] | 手動ジョグで実測 |
| `--hover` | 真上で待機する Z [mm] | 障害物がなければ 50 で OK |
| `--press` | 接触後さらに押し込む量 [mm] | 吸着が弱い場合に増やす |
| `--dx` | X 方向の補正 [mm] | 先端マーカーの貼り位置で決まる |
| `--dy` | Y 方向の補正 [mm] | 同上 |

### XY オフセット補正について

先端マーカー（ID 0）の中心と吸盤の先端中心がズレている場合、  
較正結果にそのズレが含まれます。`--dx` / `--dy` で補正します。

例：先端マーカーが吸盤中心から +X 方向に 5cm ずれている → `--dx 50`

実際に `pick_marker` を実行してアームが物体の真上に来た時点で横ズレを目視確認し、  
`--dx` / `--dy` を調整してください。

---

## 13. Pick & Place（2マーカー間搬送）

ID 2 のマーカーが貼った物体を持ち上げ、ID 3 のマーカーの真上で離します。

### 事前準備

1. コントロールスタック起動（`MAGICIAN_TOOL=suction_cup`）
2. 先端マーカー（ID 0）は**外す**
3. ID 2（ピック元）と ID 3（置き場）のマーカーが両方カメラに見える配置にする

```bash
# 検出ノード（2 マーカーのサイズを指定）
ros2 run dobot_vision aruco_detector --sizes "2:16,3:16" &

# Pick & Place 実行
ros2 run dobot_vision pick_and_place \
  --source-id 2 \
  --dest-id   3 \
  --pick-z    -15 \
  --hover     50 \
  --dx        50
```

### シーケンス

```
[検出] source ID2・dest ID3 が両方見えるまで待つ
[1] source 真上（hover Z）へ移動
[2] 降下（pick_z - press まで）
[3] 吸盤 ON → 0.8 秒待つ
[4] 持ち上げ（hover Z）
[5] dest 真上（hover Z）へ移動
[6] 吸盤 OFF（物体を離す）→ 0.8 秒待つ
[7] 上昇（hover Z）
[完了]
```

実行前に計画が表示され、Enter で確認してから動作開始します。

---

## 14. トラブルシューティング集

### `launch configuration 'port' does not exist`

`port_arg` を `LaunchDescription` の return リストに追加していない。  
`return LaunchDescription([port_arg, ...])` を確認してください。

---

### `Dobot is disconnected`

- USB ケーブルと電源が接続されているか確認
- `lsusb` で `QinHeng Electronics` が見えるか確認
- `ls /dev/ttyACM*` でポートを確認
- `port:=/dev/ttyACM0` を launch コマンドに追加

---

### `PackageNotFoundError: dobot-bringup` (または他の dobot パッケージ)

setuptools のバージョン問題です。

```bash
pip3 install 'setuptools==65.5.1'
rm -rf ~/dobot_ws/build ~/dobot_ws/install
cd ~/dobot_ws && colcon build --symlink-install
```

---

### `/dobot_pose_raw` の値がミリメートルのはずなのに小さすぎる

ドライバが内部で mm → m 変換（÷1000）しています。  
取得した値に `* 1000.0` を掛けて mm に戻してください。

```python
# 正しい処理例
x_mm = msg.data[0] * 1000.0
```

---

### `RuntimeError: PTP_action サーバ未検出`

コントロールスタックが起動していないか、まだ起動中です。  
起動後 18〜20 秒程度待ってから再実行してください。

---

### `Goal was rejected`（目標拒否）

ロボットの可動範囲外です。

- X/Y が大きすぎる（リーチ超過、最大半径約 320mm）
- Z が低すぎる（机面より下には行けない ※ 台でかさ上げで解決）
- 先端マーカーを先端に貼ったまま較正していない場合、位置がズレる

---

### `xioctl(VIDIOC_S_FMT) failed, errno=16 Device or resource busy`

別の aruco_detector プロセスがカメラを掴んでいます。

```bash
ps aux | grep aruco_detector
kill <PID>
```

---

### Y 方向にズレる（位置依存のズレ）

較正の残差が原因のことが多いです。

- 較正点数を増やす（30 点以上推奨）
- Z 高さを 3 段以上（80mm, 30mm, -10mm など）でカバーする
- `--dy` で固定補正を加える

---

### 吸着が弱い / 途中で落とす

- `--press` を増やす（例：`--press 5`）
- 対象物の表面が平らか確認
- 吸盤の向きが物体面に垂直か確認

---

## 15. 各ノードの起動コマンド早見表

```bash
# ==========================================
# 0. 前準備（毎回必要）
# ==========================================
source ~/dobot_ws/install/setup.bash

# ==========================================
# 1. コントロールスタック（ターミナル A）
# ==========================================
export MAGICIAN_TOOL=suction_cup
ros2 launch dobot_bringup dobot_magician_control_system.launch.py port:=/dev/ttyACM0

# ==========================================
# 2. ArUco 検出ノード（ターミナル B）
# ==========================================
# Pick & Place の場合（ID 2: ピック元, ID 3: 置き場）
ros2 run dobot_vision aruco_detector --sizes "2:16,3:16"

# 較正時（先端 ID 0 を全方向で検出）
ros2 run dobot_vision aruco_detector --sizes "0:40"

# ==========================================
# 3. 自動較正（ターミナル C、較正時のみ）
# ==========================================
python3 ~/dobot_ws/auto_calibrate.py

# ==========================================
# 4. Pick & Place（ターミナル C）
# ==========================================
ros2 run dobot_vision pick_and_place \
  --source-id 2 --dest-id 3 \
  --pick-z -15 --hover 50 --dx 50

# ==========================================
# 補助：現在位置確認
# ==========================================
ros2 topic echo /dobot_pose_raw
# ※ 位置はメートル単位。表示値 × 1000 = mm

# ==========================================
# 補助：吸盤テスト
# ==========================================
ros2 service call /dobot_suction_cup_service \
  dobot_msgs/srv/SuctionCupControl "{enable_suction: true}"
ros2 service call /dobot_suction_cup_service \
  dobot_msgs/srv/SuctionCupControl "{enable_suction: false}"
```

---

## システム全体の構成まとめ

```
Intel RealSense D435i
        │ USB
        ▼
[aruco_detector]
 solvePnP で 3D 位置推定
 /aruco/marker_2 → (X, Y, Z) m
 /aruco/marker_3 → (X, Y, Z) m
        │
        ▼
[pick_and_place]
 較正変換（アフィン: A @ cam_mm + b）
 カメラ座標 mm → ロボット座標 mm
 XY オフセット補正（--dx, --dy）
        │
        ▼
[/PTP_action]          [/dobot_suction_cup_service]
 PointToPoint アクション    吸盤 ON/OFF サービス
        │                        │
        └────────────────────────┘
                    │
                    ▼
           Dobot Magician
             (USB /dev/ttyACM0)
```

---

## ハンドアイ較正の精度について

| ラウンド | 手法 | 点数 | 平均誤差 |
|--------|------|------|---------|
| 1 | 相似変換 | 15 点 | 3.97 mm |
| 2 | アフィン | 18 点 | 1.73 mm |
| 3 | アフィン | 34 点 | 2.12 mm |
| 4 | アフィン + solvePnP | 34 点 | 2.59 mm |

- 相似変換で s ≈ 0.81 が毎回出るのは RealSense の深度スケール誤差による
- アフィン変換がこのスケール誤差を吸収するため常に採用
- ピック精度は較正残差 2〜4mm + 吸盤の遊び 2〜3mm 程度

---

## おわりに

このプロジェクトで実現した機能：

1. ROS 2 Humble + magician_ros2 で Dobot Magician を PC から制御
2. RealSense D435i + solvePnP で ArUco マーカーを 3D 検出
3. 自動ハンドアイ較正（アフィン変換、平均誤差 2〜4mm）
4. 吸盤による物体のピック
5. 2 マーカー間の Pick & Place 自動動作

次のステップ候補：
- 複数物体の仕分け（ID マップで置き場を切り替え）
- 先端マーカーの貼り直しで `--dx/--dy` 補正ゼロ化
- マーカーなしの物体認識（YOLOv8 などに置き換え）
- 複数物体の連続ピック

---

*作成日: 2026-06-16 / 環境: Ubuntu 22.04 / ROS 2 Humble / RealSense D435i / Dobot Magician*
