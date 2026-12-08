# 개발 안내 — 저장소 구성 · 협업 규칙 · 시험 방법

팀원이 같은 코드를 나눠 고치기 위한 안내입니다. 이 저장소는 **LIMO의 `~/wego_ws/src` 자리**에 그대로 들어가는 catkin 작업공간 `src` 폴더입니다.

## 1. 폴더 구성

| 폴더 | 내용 | 주로 고치는 사람 |
|---|---|---|
| `limo_ros/` | LIMO 기본 패키지. **SLAM·주행 핵심**: `limo_bringup/launch`, `param`(planner·costmap·amcl·ekf), `scripts`(웹 대시보드 서버, 후진 복구), `maps`, `web` / `limo_base`(바퀴 드라이버) | 주행·SLAM 담당 |
| `ydlidar_ros/` | 라이다 드라이버 | (거의 안 고침) |
| `ros_astra_camera/` | 뎁스 카메라 드라이버 | (거의 안 고침) |
| `src/darknet_ros`, `yolov3-pytorch-ros-master/`, `src/scripts/vision` | YOLO 탐지 | 인지 담당 |
| `agilex_pure_pursuit/`, `detect_mark/`, `lifter_ctr/`, `voice/`, `basics/`, `limo_application-master/`, `limo_examples-master/` | 기존 예제·기능 | 필요할 때 |
| `shipyard_control/` | 관제 대시보드 (노트북에서 실행, ROS 불필요) — 사용법은 그 폴더의 README.md, DEMO.md | 관제 담당 |
| `tools/limo_start_shortcut/` | LIMO 바탕화면 바로가기와 실행 스크립트 (`bashes/*.sh`, `desktop/`) | 누구나 |
| `tools/fake_limo/` | 로봇 없이 주행 시험하는 가짜 LIMO | 누구나 |

LIMO에서는 `~/limo_start_shortcut`, `~/shipyard_control` 가 이 저장소 안 폴더를 가리키는 바로가기(심볼릭 링크)입니다. 바탕화면 아이콘은 예전처럼 동작합니다.

### 원본 버전 (외부에서 받아 온 패키지)

아래 패키지는 원래 각자의 Git 저장소였는데, **고친 내용을 팀이 같이 쓰려고 일반 폴더로 바꿔** 넣었습니다. 원본 기록은 LIMO의 `~/wego_ws/git_backup_20261209/` 에 보관되어 있습니다.

| 폴더 | 원본 | 받아 온 버전 |
|---|---|---|
| `limo_ros` | github.com/agilexrobotics/limo_ros | `4d7dc93` |
| `ydlidar_ros` | github.com/YDLIDAR/ydlidar_ros | `ea330a0` |
| `agilex_pure_pursuit` | AgileX 내부 저장소 | `51d944c` |
| `detect_mark` | gitee.com/doulong3/tools | `d66091f` |
| `detect_mark/ar_track_alvar` | github.com/ros-perception/ar_track_alvar | `a870d5f` |

### 저장소에 없는 것 (`.gitignore`)

- `build/`, `devel/`: 각자 `catkin_make` 로 만듭니다.
- **YOLO 가중치**(`*.weights`, `*.pt`, `*.engine` 등): GitHub 파일 크기 제한(100 MB) 때문에 뺐습니다. LIMO의 `src/darknet_ros/darknet_ros/yolo_network_config/weights/` 에 있습니다. 다른 기기로 옮길 땐 USB나 공유 드라이브로 따로 복사하세요.
- 녹화 데이터(`*.bag`), 로그, 관제 서버 실행 기록(`shipyard_control/data/`).

## 2. 협업 규칙

1. **`main` = LIMO에서 바로 돌아가는 상태.** 깨진 코드를 `main`에 올리지 않습니다. 시연용으로 잘 되는 상태에는 태그를 남깁니다 (`git tag demo-ready && git push origin demo-ready`).
   LIMO의 Git은 2.17 이라 `git switch` 가 없습니다. 브랜치 이동은 `git checkout` 을 쓰세요.
2. **작업은 각자 브랜치에서.** 이름 예시: `slam/cartographer-tuning`, `nav/no-backup`, `perception/yolo-trt`, `control/ui-fix`. 끝나면 GitHub에서 **Pull Request**를 만들고, 다른 팀원이 한 번 보고 합칩니다.
3. **LIMO는 한 번에 한 명.** 단톡방에 "지금 ○○ — `브랜치이름`으로 LIMO 시험 중"이라고 남기고, 끝나면 `main`으로 돌려 둡니다.
4. **로봇에서 고쳤으면 바로 커밋·푸시.** LIMO에만 있는 변경은 다음 사람이 브랜치를 바꾸면 섞이거나 사라집니다.
5. **튜닝 값은 말 대신 커밋으로.** `param/*.yaml` 을 바꾸면 커밋 메시지에 "왜, 무엇을, 결과"를 적습니다. 예: `planner: escape_vel -0.1→0 (벽 근처 후진 방지), 3회 시험 정상`.
6. **기존 바탕화면 바로가기 동작은 그대로 유지.** `limo_bringup` 의 공용 launch·param 기본값을 바꾸지 말고, 새 동작은 `*_web.launch` 나 새 인자(arg)로 추가합니다. 공용 파일을 바꾸면 `lidar_slam`, `lidar_navigation` 바로가기 동작도 함께 바뀝니다.

### 커밋한 사람 표시

LIMO에서 커밋할 때는 각자 이름이 남도록 커밋마다 지정합니다.
```
git -c user.name="홍길동" -c user.email="본인 GitHub 이메일" commit -m "..."
```
본인 노트북에서는 처음에 한 번 `git config --global user.name / user.email` 을 설정하면 됩니다.

## 3. 일하는 방법

### A. LIMO에서 바로 (VS Code Remote-SSH)

```
cd ~/wego_ws/src
git checkout main && git pull               # 최신으로
git checkout -b nav/no-backup               # 내 브랜치 만들기 (이미 있으면 git checkout nav/no-backup)
# … VS Code 로 수정 …
cd ~/wego_ws && catkin_make                  # C++ / msg 를 고쳤을 때만 필요 (launch·yaml·python 은 불필요)
# … 시험 (아래 4장) …
cd ~/wego_ws/src && git add -A && git commit -m "무엇을 왜" && git push -u origin nav/no-backup
git checkout main                            # 다음 사람을 위해 main 으로 돌려 두기
```

- VS Code 원격 서버는 하나에 메모리 약 660 MB를 씁니다 (LIMO 전체 4 GB). **동시에 여러 명이 붙지 마세요.**
- 다른 사람이 붙어 있는지 확인: `who`

### B. 본인 노트북에서 (ROS 설치 없음)

```
git clone https://github.com/miseong2/AMRs-Autonomous-Mobile-Robots-for-Material-Transportation-in-Shipyard-Yards.git
git checkout -b slam/cartographer-tuning
# … 수정 → 커밋 → git push -u origin slam/cartographer-tuning …
```

노트북에서는 고치기만 하고, **시험은 LIMO에서** 그 브랜치를 받아서 합니다 (`git fetch && git checkout slam/cartographer-tuning`).

## 4. 시험 방법 (실제 주행 전에)

| 단계 | 명령 | 확인되는 것 |
|---|---|---|
| ① 기본 점검 | `roslaunch --nodes limo_bringup <파일>.launch` / `python -m py_compile <파일>.py` / `catkin_make` | launch 오타, 빠진 파일, 문법·빌드 오류 |
| ② 가짜 LIMO 주행 | `tools/fake_limo/run_fake_nav.sh start <맵이름>` → 웹 대시보드(`http://<LIMO IP>:8000`)에서 목적지 지정 → `… stop` | 경로 계획, 도착, 주행 설정(param) 변경 효과, 관제 대시보드 연동 |
| ③ 녹화 재생 (SLAM) | 아래 참고 | 같은 데이터로 gmapping·cartographer 설정 비교 |
| ④ 실제 주행 | 바탕화면 `web_dashboard` 바로가기 | 마지막 확인 (바퀴 미끄러짐, 실제 장애물) |

가짜 LIMO는 실제 로봇 프로그램(`1. limo_bringup_without_tf`)과 **동시에 켜면 안 됩니다** (스크립트가 막아 줍니다).

### 녹화 재생으로 SLAM 시험

```
# 1) 실제 로봇으로 한 번 녹화 (1. limo_bringup_without_tf 만 켜고 천천히 몰기)
rosbag record -O ~/bags/hall.bag /scan /odom /imu /tf_static
# 2) 로봇 프로그램을 끄고 재생하며 맵 만들기 (설정을 바꿔 가며 반복)
rosparam set use_sim_time true
roslaunch limo_bringup limo_gmapping.launch use_rviz:=false     # 또는 cartographer
rosbag play --clock ~/bags/hall.bag
# 3) 끝나면 tools/limo_start_shortcut/bashes/save_map_as.sh 로 저장해 비교
```
녹화 파일(`*.bag`)은 크므로 저장소에 올리지 않습니다.

## 5. 새 LIMO(또는 SD카드를 새로 만든 경우)에 설치

1. LIMO 기본 이미지(ROS Melodic, Jetson Nano)에서 `~/wego_ws/src` 를 이 저장소로 바꿉니다.
   ```
   cd ~/wego_ws && mv src src_old && git clone <저장소 주소> src
   ```
2. YOLO 가중치를 `src/darknet_ros/darknet_ros/yolo_network_config/weights/` 에 복사합니다.
3. 빌드: `cd ~/wego_ws && catkin_make`
4. 바로가기: `ln -s ~/wego_ws/src/tools/limo_start_shortcut ~/limo_start_shortcut && cp -r ~/limo_start_shortcut/desktop/* ~/Desktop/`
5. 관제 대시보드: `ln -s ~/wego_ws/src/shipyard_control ~/shipyard_control` (노트북에는 이 폴더만 복사해도 됨)
6. 추가로 필요한 패키지: `ros-melodic-rosbridge-server`, `ros-melodic-robot-localization`, `ros-melodic-cartographer-ros`, `ros-melodic-global-planner` (기본 이미지에 없으면 `sudo apt install`)
