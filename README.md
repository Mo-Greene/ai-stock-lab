# STOCKLAB

국장·미장 AI 종목 분석 · 가상 매매 시뮬레이션 리그 · 과거 백테스팅 플랫폼

## 로컬 실행 방법

1. `.env.example`을 복사해 `.env` 파일을 생성하고 비밀번호를 설정합니다 (`.env`는 `.gitignore`에 의해 Git에 절대 포함되지 않습니다).
   ```powershell
   Copy-Item .env.example .env
   ```
2. Docker Compose로 로컬 실행합니다.
   ```powershell
   docker compose up -d --build
   ```
3. 브라우저에서 http://localhost:8501 으로 접속합니다.

## GitHub Actions CI/CD 설정 (Secrets 전용)

* `main` 푸시 / PR: **CI 자동 실행** (시크릿 유출 스캔 · Python 문법 검사 · Docker 빌드 검증)
* 버전 태그 푸시(`git tag v0.1.0 && git push origin v0.1.0`) 또는 수동 실행(`workflow_dispatch`): **미니PC 자동 배포**

코드에는 어떤 키나 IP도 저장하지 않습니다. GitHub Repository **Settings → Secrets and variables → Actions**에 아래 시크릿을 등록합니다.

| Secret 이름 | 설명 |
| :--- | :--- |
| `TS_OAUTH_CLIENT_ID` | Tailscale OAuth Client ID (`tag:ci` 권한) |
| `TS_OAUTH_SECRET` | Tailscale OAuth Secret |
| `DEPLOY_HOST` | 미니PC Tailscale IP |
| `DEPLOY_USER` | 미니PC SSH 사용자명 |
| `DEPLOY_SSH_KEY` | 배포 전용 Ed25519 개인키 (공개키는 미니PC `~/.ssh/authorized_keys`에 등록) |
| `DEPLOY_PATH` | 미니PC 배포 경로 (예: `~/homelab/stock-lab`) |

> 미니PC의 `~/homelab/stock-lab/.env` 파일은 서버에 수동으로 1회만 생성해 두며, CI/CD 배포 시 덮어쓰지 않고 보존됩니다.
