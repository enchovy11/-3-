# AMRs-Autonomous-Mobile-Robots-for-Material-Transportation-in-Shipyard-Yards

조선소 야드 자재 운반을 위한 자율주행 AMR
— 정해진 적치장까지 정확하게 도착하는 자율주행

## 개요

조선소 야드에서 자재를 옮기는 AMR은 좁은 통로를 지나 정해진 적치 위치에 정확히 서야 합니다.
이 프로젝트는 LIMO 1대로 1/10 스케일 미니 야드를 만들고, **지도 작성 → 위치 추정 → 경로 주행 → 목표 도착**의 정확도를 측정하며 높이는 것을 목표로 합니다.
관제 대시보드에서 운반 오더를 내리면 LIMO가 적치장으로 주행합니다.

## 핵심 기능

- **지도 작성 (SLAM)** — gmapping / cartographer로 미니 야드 지도 작성, 두 방식의 지도 품질 비교
- **위치 추정** — AMCL + 오도메트리·IMU 융합(EKF)으로 지도 위 위치를 정확하게 유지
- **경로 주행** — move_base로 적치장까지 주행, 도착 위치·방향 오차를 줄이도록 파라미터 조정
- **장애물 대응** — 라이다로 통로 위 장애물을 감지해 정지·우회
- **관제 연동** — 관제 대시보드의 운반 오더를 move_base 목표로 전송 ([shipyard_control](shipyard_control/README.md))

## 시스템 구성

```
[관제 대시보드] → 운반 오더 → move_base 목표
                                  ↓
[라이다·휠 오도메트리·IMU] → EKF → AMCL 위치 추정 → 경로 계획·주행 → LIMO
```

## 기술 스택

| 분야 | 사용 기술 |
|---|---|
| 하드웨어 | AgileX LIMO (Jetson Nano, 2D LiDAR, IMU) |
| 지도·위치 | ROS Melodic, gmapping / cartographer, AMCL, robot_localization |
| 주행 | move_base (global_planner + TrajectoryPlannerROS) |
| 관제 | Python 웹 서버 + 브라우저 대시보드 |

## 평가 지표 (목표 초안)

| 영역 | 지표 | 목표 |
|---|---|---|
| 도착 정확도 | 목표 지점 도착 위치 오차 | ≤ 5 cm |
| 도착 정확도 | 도착 방향 오차 | ≤ 5° |
| 주행 신뢰성 | 적치장 왕복 주행 성공률 (중간 개입 없이) | ≥ 95% |
| 위치 추정 | AMCL 추정 위치와 실제 위치 차이 | ≤ 5 cm |
| 안전 | 장애물·벽 충돌 | 0회 |

## 범위

- 실차: LIMO 1대, 실내 미니 야드
- 이번 기간에서 제외: 카메라 기반 객체 탐지(YOLO), 수요 예측, 다중 AMR 배차

## 기간

2026.11.30 ~ 2026.12.18 (3주)

## 개발 안내

저장소 구성, 협업 규칙(브랜치·Pull Request), 로봇 없이 시험하는 방법, 새 LIMO 설치 방법은 **[DEVELOP.md](DEVELOP.md)** 를 보세요.
관제 대시보드 사용법과 시연 진행은 [shipyard_control/README.md](shipyard_control/README.md), [shipyard_control/DEMO.md](shipyard_control/DEMO.md) 에 있습니다.
