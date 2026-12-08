# AMRs-Autonomous-Mobile-Robots-for-Material-Transportation-in-Shipyard-Yards

조선소 야드 자재 운반을 위한 자율주행 AMR
— 작업자 혼재 환경 인지와 수요 예측 기반 배차 시스템

## 개요

조선소 야드는 작업자·지게차·적치물이 한 공간에 섞여 있고, 위험구역이 바닥 표시로만 구분되며, 운반 요청이 입고 일정에 따라 특정 시간대에 몰립니다.
이 프로젝트는 야드 환경을 인식해 **스스로 감속·정지·우회**하고, **예측된 운반 수요에 따라 배차**되는 자재 운반 AMR을 1/10 스케일 미니 야드에서 구현·검증합니다.

## 핵심 기능

- **인지 (DL)** — YOLO로 작업자·지게차·블록 탐지, 바닥 통로선·위험구역 분할 (Jetson Nano + TensorRT)
- **대상별 주행 규칙** — 사람은 감속, 지게차는 정지 후 양보, 블록은 우회. 위험구역 안에서는 더 멀리서 반응
- **수요 예측 (ML)** — 선적·통관 일정으로 시간대별 운반 수요 예측 (이동평균 vs LightGBM)
- **선제 배차** — 요청 전에 AMR을 입고장 근처 대기 위치로 이동, 다중 AMR 배차는 SimPy 시뮬레이션
- **배차 → 실차 연결** — 배차 결과를 LIMO의 Nav2 목표로 전송

## 시스템 구성

```
[입고 일정] → 수요 예측(ML) → 배차 시뮬레이션 → Nav2 목표
                                                    ↓
[카메라·라이다] → 탐지·분할(DL) → 주행 판단 규칙 → LIMO 주행
```

## 기술 스택

| 분야 | 사용 기술 |
|---|---|
| 하드웨어 | AgileX LIMO (Jetson Nano, 카메라, 2D LiDAR) |
| 인지 | YOLO, Segmentation, TensorRT |
| 주행 | ROS, SLAM (gmapping / cartographer), Nav2 |
| 운반 계획 | LightGBM, SimPy |

## 평가 지표 (목표 초안)

| 영역 | 지표 | 목표 |
|---|---|---|
| 인지 | 탐지 mAP@0.5 / 분할 IoU | ≥ 0.7 / ≥ 0.6 |
| 인지 | 차량 탑재 추론 속도 | ≥ 10 FPS |
| 안전 주행 | 작업자 접근 시 감속·정지 성공률 | ≥ 95% |
| 안전 주행 | 위험구역 침범·통로 이탈 | 0회 |
| 운반 계획 | 평균 대기시간·총 주행거리 | 즉시 배차 대비 감소 |

## 범위

- 실차: LIMO 1대 단일 차량 회피·주행
- 시뮬레이션: 다중 AMR 배차
- 실제 야드 장비·야외 환경·실데이터 연동은 후속 과제

## 기간

2026.11.30 ~ 2026.12.18 (3주)

## 개발 안내

저장소 구성, 협업 규칙(브랜치·Pull Request), 로봇 없이 시험하는 방법, 새 LIMO 설치 방법은 **[DEVELOP.md](DEVELOP.md)** 를 보세요.
관제 대시보드 사용법과 시연 진행은 [shipyard_control/README.md](shipyard_control/README.md), [shipyard_control/DEMO.md](shipyard_control/DEMO.md) 에 있습니다.
