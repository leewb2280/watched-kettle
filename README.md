# Watched Kettle

[한국어](README.md) · [English](README.en.md)

[로드맵](ROADMAP.md) · [0.15.17 패치노트](docs/release-notes/v0.15.17.md) · [배포 준비 상태](RELEASE_READINESS.md)

**코딩 에이전트의 작업 상태를 알려 주는 데스크톱 펫**

<a href="https://github.com/leewb2280/watched-kettle/releases/latest">
  <img src="https://img.shields.io/badge/Windows%EC%9A%A9%20%EC%B5%9C%EC%8B%A0%20%EB%B2%84%EC%A0%84%20%EB%B0%9B%EA%B8%B0-2563EB?style=for-the-badge" alt="Windows용 최신 버전 받기" height="40">
</a>

Windows 10 이상 · 64비트 · 한국어·English UI · 베타

Codex·Claude Code·Antigravity가 작업하는 동안 화면 위의 작은 펫이 상태를 알려 줍니다.
작업 완료나 확인 요청은 말풍선으로 확인하고, 남은 사용 한도는 위젯으로 살펴보세요.
에이전트 연결 없이 펫만 사용할 수도 있습니다.

<img src="docs/public/images/pet-bubbles.png" alt="펫 위에 프로젝트별 작업 상태 말풍선이 쌓인 모습. Codex·Claude Code·Antigravity 카드에 출처 색 점이 붙어 있다" width="280">

*프로젝트별로 작업 중인 대화와 확인 요청을 모아 보여 줍니다. 두 도구를 함께 쓰면 출처 색 점으로 구분합니다.*

<img src="docs/public/images/usage-widget.png" alt="Codex·Claude Code·Antigravity 남은 한도를 보여 주는 사용량 위젯" width="500">

*펫 옆에서 남은 사용 한도와 초기화 시각을 확인합니다. 위젯의 큰 백분율 숫자는 남은 한도입니다.*

> A watched pot never boils — 지켜보는 주전자는 끓지 않는다.

> **비공식 프로젝트입니다.** Watched Kettle는 OpenAI, Anthropic 또는 Google이 만들거나 승인한 제품이 아니며,
> 각 회사와 관계가 없습니다. Codex는 OpenAI, Claude Code는 Anthropic, Antigravity는 Google의 제품입니다.

## 빠르게 시작하기

1. **내려받기:** [최신 Releases](https://github.com/leewb2280/watched-kettle/releases/latest)에서
   `WatchedKettle-<버전>-public-unsigned-setup.exe`와 같은 이름의 `.exe.sha256` 파일을 받습니다.
   아래 방법으로 SHA-256을 확인한 뒤 설치 파일을 실행하세요.
2. **구성 선택:** 펫만 쓰려면 `펫만`, 작업 상태와 사용량도 보려면 `펫 + 비서`를 고릅니다.
3. **도구 선택:** `펫 + 비서`라면 이 PC에서 사용하는 Codex·Claude Code·Antigravity를 고릅니다.
   설정 폴더가 있는 도구는 미리 체크되어 있고, 설치 뒤에도 설정창 `연결·진단`에서 바꿀 수 있습니다.
   각 도구는 별도로 설치·로그인해 두어야 합니다.
4. **실행과 확인:** 설치 후 Watched Kettle를 실행하고 펫을 우클릭해 `설정`을 엽니다.
   비서 구성에서는 `연결·진단`에서 선택한 도구의 상태를 보고 `연결 점검`을 누릅니다.
   이미 열려 있던 **Claude Code·Antigravity 세션은 다시 시작**한 뒤 새 작업으로 상태 표시를 확인하세요.

관리자 권한 없이 현재 사용자에게 설치됩니다. 설치·제거 화면은 한국어와 English 중에서 고를 수 있고,
앱도 두 언어를 지원합니다. 앱 설정의 언어에서 고른 뒤 앱을 다시 실행하세요.
다른 언어로 번역하거나 문구를 고치려면 같은 화면의 **편집용 팩으로 복사**로 전체 문구가 담긴
팩을 만들고, 열린 폴더의 `messages.json`을 고친 뒤 앱을 다시 실행합니다.
번역하지 않은 문구는 영어로 보입니다. 자세한 방법은 [언어팩 안내](docs/language-packs.md)를 참고하세요.

<details>
<summary>설치 파일의 SHA-256 확인하기</summary>

설치 파일과 `.exe.sha256` 파일을 같은 폴더에 저장하고, 그 폴더에서 PowerShell을 엽니다.
아래 파일명을 실제로 받은 버전의 이름으로 바꿔 실행하세요.

```powershell
Get-FileHash -LiteralPath '.\WatchedKettle-<버전>-public-unsigned-setup.exe' -Algorithm SHA256
Get-Content -LiteralPath '.\WatchedKettle-<버전>-public-unsigned-setup.exe.sha256'
```

첫 명령의 `Hash` 값과 두 번째 명령이 보여 주는 파일명 앞의 해시가 같아야 합니다(대소문자 무관).
다르면 실행하지 말고 두 파일을 다시 내려받으세요.

</details>

설치 파일은 아직 코드 서명이 없어 Windows SmartScreen 경고가 나올 수 있습니다.
배포 출처와 SHA-256을 확인했다면 `추가 정보 → 실행`으로 진행할 수 있습니다.
자세한 절차는 [설치와 실행](docs/user-guide.md#설치와-실행)을 참고하세요.

### 어떤 구성을 고르면 되나요?

한 설치기에서 선택합니다. **펫만** 구성에는 비서 코드가 들어가지 않습니다.

| | 펫만 | 펫+비서 |
| --- | --- | --- |
| 데스크톱 펫·설정창·자동 시작 | ✅ | ✅ |
| 작업 상태·프로젝트 말풍선·알림 | – | ✅ |
| 사용량 위젯·알림 기록 | – | ✅ |
| Codex·Claude Code·Antigravity 연결(hook) | 설치하지 않음 | 도구별로 선택해서 설치 |

연결할 때 각 도구의 사용자 설정에 이 앱의 hook(작업 상태를 전달하는 연결 항목)만 추가합니다.
연결 해제·구성 변경·제거 때도 관리 항목만 지우며, 다른 hook과 설정은 그대로 둡니다.

## 주요 기능

### 작업 상태 확인

펫+비서 구성에서는 작업 중·확인 필요·완료·실패를 펫 동작과 프로젝트별 말풍선으로 확인합니다.
설정창 `알림 기록`에서 지난 알림을 살펴보고, 집중하고 싶을 때는 알림을 잠시 쉴 수 있습니다.
두 가지 이상 도구를 함께 쓰면 Codex는 보라색, Claude Code는 주황색, Antigravity는 청록색 점으로 구분합니다.

말풍선 제목을 눌렀을 때의 동작은 [아래 지원 범위](#지원-범위)를 참고하세요.
표시 시간과 세부 조작은 [프로젝트 말풍선](docs/user-guide.md#프로젝트-말풍선)에 있습니다.

### 남은 한도 확인

펫 옆 위젯과 설정창의 `사용량`에서 남은 한도·초기화 시각·오늘 시간대별 활동을 확인합니다(펫+비서).
`연결·진단`에서 각 도구(`Claude Code 사용`·`Antigravity 사용`)와 `한도 가져오기`를 켜면 status line을 통해 한도가 갱신됩니다.
Claude Code는 터미널에서 쓸 때(VS Code 확장 패널만 사용하면 갱신되지 않음), Antigravity는 Antigravity CLI를 쓸 때 갱신됩니다.
Antigravity CLI(`agy`)가 설치돼 있으면 Antigravity 앱·편집기만 쓸 때도 정한 주기(기본 5분)로 한도를 가져옵니다.

<img src="docs/public/images/settings-usage.png" alt="Codex·Claude Code·Antigravity의 남은 한도와 초기화 시각을 카드로 보여 주는 설정창 사용량 현황 화면" width="720">

*더 자세한 사용량과 기록은 설정창에서 확인합니다. 위젯은 링·막대·칩 모양으로 바꿀 수 있습니다.*

측정 범위와 설정은 [사용량 안내](docs/user-guide.md#사용량)를 참고하세요.

### 펫과 화면 꾸미기

펫은 마우스를 따라보고 대기 중 자동 행동을 하며, 선택형 좌우 걷기도 지원합니다.
크기·불투명도·그림자·항상 위를 조절하고 직접 만든 펫을 추가할 수 있습니다.
마지막 펫과 위치를 기억하며, 모니터 구성이 바뀌면 안전한 위치로 복원합니다.
트레이 메뉴, Windows 자동 시작, 중복 실행 방지도 제공합니다.
펫을 더블클릭하면 설정창 홈을 엽니다. `VS Code 열기`, `Codex 열기`, `Claude Code 열기`, `Antigravity 열기`, `손 흔들기만`으로 바꿀 수 있습니다.
펫이나 위젯이 다른 창을 가리면 **고정**해서 클릭이 뒤의 창으로 지나가게 하고, 원하는 전역 단축키로 켜고 끕니다.
펫은 PNG/WebP 이미지 외에 펫 ZIP·폴더, CodexPetDB·Pets Codex의 설치 명령어, Codex에 설치된 펫에서 가져올 수 있습니다.
설정창 `정보`에서 버전, 이번 버전의 새로운 기능, 오픈소스 라이선스를 확인합니다.

<img src="docs/public/images/settings-pet-behavior.png" alt="설정창 펫 동작·화면 탭. 더블클릭 동작, 펫 고정, 펫 고정 단축키 Ctrl+Alt+F9 설정이 보인다" width="480">

*`꾸미기 → 펫 → 동작·화면`에서 더블클릭 동작과 펫 고정, 고정 단축키를 정합니다.*

말풍선은 색·모양·테두리·사진·스티커로 꾸밀 수 있습니다.
자세한 설정은 [꾸미기](docs/user-guide.md#꾸미기), 직접 만든 패키지는
[펫 패키지 규격](docs/pet-package-format.md)을 참고하세요. 패키지에 말풍선 장식과 후광도 포함할 수 있습니다.

펫 관리에서 검색·표시·순서 변경을 하고, 직접 추가한 펫을 앱 전용 휴지통으로 옮겼다가 복원할 수 있습니다.
여러 펫을 골라 한 번에 처리하며 진행·부분 실패·남은 작업 중단도 확인합니다. 기본 제공 펫은 보호하며,
휴지통은 자동으로 비우지 않고 영구 삭제는 확인 후 진행합니다.

## 지원 범위

| 도구·실행 위치 | 말풍선 제목을 누르면 |
| --- | --- |
| Codex Windows 앱 | 해당 대화 열기. 미검증 버전이나 이동 실패 시 Codex 열기 또는 연결 안내로 대체 |
| Claude Code — VS Code 확장 패널 | 패널의 해당 대화 열기 시도. 실제 클릭 동작은 미확인 |
| Claude Code — VS Code 내장 터미널 | 해당 폴더의 VS Code 창 열기(특정 터미널 탭으로 이동하지 않음) |
| Claude Code — 그 밖의 터미널 | Watched Kettle의 활동 목록 열기 |
| Claude Code — Claude 데스크톱 앱 | Claude 앱 창 열기(그 대화로 이동하지 않음). 실제 클릭 동작은 미확인 |
| Antigravity — VS Code 내장 터미널 | 해당 폴더의 VS Code 창 열기 |
| Antigravity — 앱 · IDE | Antigravity 앱 열기 |
| Antigravity — 일반 CLI 터미널 | Watched Kettle의 활동 목록 열기 |

Claude 데스크톱 앱은 hook 실행만 확인했고, 다른 IDE·`claude -p`의 지원은 확인하지 않았습니다.
지원 환경과 실제 검증 이력은 [지원 범위](docs/support-scope.md)와
[Claude Code 지원 범위](docs/support-claude-code.md)를 확인하세요. 연결이 실패해도 펫은 계속 동작합니다.

## 자주 묻는 질문

### Windows에서 설치 경고가 나와요

현재 설치 파일에는 코드 서명이 없어 SmartScreen이 경고할 수 있습니다.
이 저장소의 Releases에서 받은 파일인지와 SHA-256을 확인한 뒤 `추가 정보 → 실행`으로 진행하세요.
[설치 안내](docs/user-guide.md#설치와-실행)

### 펫은 보이는데 작업 상태가 나오지 않아요

`펫 + 비서` 구성을 설치했는지 확인하고, 펫 우클릭 → `설정 → 연결·진단`에서 해당 도구의
연결 상태와 `연결 점검` 결과를 확인하세요. Claude Code는 연결 전에 열려 있던 세션을 다시 시작해야 합니다.
[첫 연결 확인](docs/user-guide.md#첫-연결-확인)

### Claude Code 한도가 표시되지 않아요

`연결·진단`에서 `Claude Code 사용`과 `한도 가져오기`를 켰는지 확인하세요.
한도는 지원되는 claude.ai Pro·Max 구독의 터미널 세션에서 첫 응답 이후에 들어옵니다.
VS Code 확장 패널만으로는 갱신되지 않습니다. [한도 안내](docs/support-claude-code.md#한도)

### Antigravity 한도가 표시되지 않아요

`연결·진단`에서 `Antigravity 사용`과 `한도 가져오기`를 켰는지 확인하세요.
한도는 Antigravity CLI 세션의 status line으로 들어오고, 앱·IDE만 쓸 때는 설치된 Antigravity CLI(`agy`)로 가져옵니다.
`agy`를 찾지 못하면 앱·IDE만 쓸 때는 갱신되지 않으니, 진단 목록의 `Antigravity CLI (agy)` 항목과 `세부 설정`의 `한도 자동 갱신 주기`를 확인하세요.
켜기 전에 열려 있던 CLI 세션은 다시 시작하세요. [Antigravity 안내](docs/support-scope.md#antigravity)

### 설정창을 닫아도 펫이 남아 있어요

설정창의 X는 설정창만 숨깁니다. 앱을 끝내려면 펫 또는 트레이 우클릭 메뉴의 `종료`,
설정창의 `펫 앱 종료`를 누르세요. [종료 방법](docs/user-guide.md#앱-종료)

### 업데이트하거나 삭제하면 설정과 기록은 어떻게 되나요?

`앱 설정 → 버전과 업데이트`에서 `업데이트 확인`을 누릅니다. 새 버전이 있으면 `업데이트`를 눌러
설치 파일 다운로드·SHA-256 검증·설치·재시작을 진행합니다. `업데이트 자동 확인`을 켜 두면(기본) 앱을 켤 때(마지막 확인 뒤 1시간이 지났을 때)와 실행 중 하루에 한 번
새 버전을 확인해 펫이 알려 줍니다. 0.15.10부터는 `업데이트 자동 설치`(기본 켜짐)로 바뀐 파일을 받아 두었다가 다음에 앱을
시작할 때 적용하며, 전체 설치 파일이 필요할 때는 직접 누를 때만 설치합니다. 설정·사용자 펫·구성 선택은 유지됩니다. 새 설치 파일을 직접 실행해 업그레이드해도 됩니다.

제거는 Windows `설치된 앱`에서 합니다. 데이터 유지(기본)·기록만 삭제·모두 삭제 중에서 고르며,
Codex·Claude Code·Antigravity 자체의 대화는 삭제하지 않고 이 앱의 연결 항목만 정리합니다.
[업데이트](docs/user-guide.md#업데이트) · [제거와 데이터](docs/user-guide.md#제거와-데이터)

## 데이터와 개인정보

이 앱에는 자체 서버가 없고 데이터는 이 PC에 저장합니다. 작업 상태와 기록은 로컬 Codex·Claude Code·Antigravity에서 읽습니다.
계정과 작업 식별자는 해시로 저장하고, 프롬프트·응답·명령·도구 출력·파일 경로·이메일은
사용량 DB와 로그에 남기지 않습니다.

앱이 직접 인터넷에 연결하는 경우는 업데이트를 확인(누를 때, 자동 확인은 앱을 켤 때와 하루 한 번)하거나 받을 때(누를 때와 자동 설치) GitHub에 요청하는 경우와,
펫 가져오기에서 설치 명령어로 **다운로드**를 누를 때 공개 펫 서비스(CodexPetDB·Pets Codex)에서 펫을 받는 경우입니다.
Codex 사용량은 로컬 Codex 프로그램에 요청하며, 그 프로그램의 외부 통신은 Codex의 동작을 따릅니다.
설치 위치는 `%LOCALAPPDATA%\Programs\WatchedKettle`, 설정과 사용자 펫은 `%LOCALAPPDATA%\WatchedKettle`입니다.
보관 범위와 삭제 방법은 [개인정보와 저장소](docs/privacy-and-storage.md)를 참고하세요.

문제 보고와 보안 신고 방법은 [SECURITY.md](SECURITY.md)에 있습니다.

## 직접 빌드하기

<details>
<summary>개발 환경과 빌드 명령 보기</summary>

필요한 것: Windows x64, 일반 CPython 3.14.x(기준 3.14.8), Node.js 22와 pnpm, (설치기) Inno Setup 6.7 이상과 Windows에 포함된 .NET Framework 4.x(실행기 컴파일).

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
pnpm --dir settings-ui install --frozen-lockfile --ignore-scripts
node settings-ui/node_modules/electron/install.js

# 소스 실행 (펫+비서). 펫만 구성은 watched_kettle.pet_entrypoint
.\.venv\Scripts\python.exe -m watched_kettle

# 포맷·린트·문서·설정창 빌드·타입·회귀 테스트
.\scripts\check.ps1

# 위 검사에 커버리지 게이트·의존성 감사까지 포함 (전체 테스트 1회)
.\scripts\check.ps1 -Quality

# 두 구성 번들과 설치기
.\scripts\build_windows.ps1 -Profile Public -Edition PetOnly
.\scripts\build_windows.ps1 -Profile Public -Edition PetAssistant
.\scripts\build_installer.ps1 -PetOnlyBundleRoot dist/public/pet-only/WatchedKettle `
  -AssistantBundleRoot dist/public/pet-assistant/WatchedKettle `
  -Compiler 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe'
```

구조는 [아키텍처](docs/architecture.md), 말풍선 변경 규칙은 [말풍선 구조와 유지 기준](docs/bubble-architecture.md),
Codex 연결 방식은 [Codex 연동](docs/codex-integration.md)에 있습니다. 보안 문제는 [SECURITY.md](SECURITY.md)를 따라 알려 주세요.

</details>

## AI를 활용한 개발

Watched Kettle은 개인이 운영하는 오픈 소스 프로젝트입니다. 지금까지 개발에 활용한 AI 도구와 주요 역할은 다음과 같습니다.

| 개발 도구 | 주요 역할 |
|---|---|
| OpenAI Codex (GPT) | 기능 구현, 리팩터링, 테스트 및 코드 리뷰 |
| Google Antigravity (Gemini) | 요구사항 분석, 아키텍처 설계, 개발 조율 및 품질 검증 |
| Anthropic Claude Code | 이전 버전의 개발 및 코드 리뷰 |

프로젝트 관리자가 개발 방향을 정하고 최종 결정을 내리며, 배포와 유지보수를 책임집니다.

## 라이선스

- 이 프로젝트의 코드와 문서: [MIT](LICENSE), Copyright (c) 2026 leewb2280
- 기본 펫 Mori Bot의 스프라이트와 앱 아이콘: [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/),
  leewb2280 — AI-assisted artwork([Mori Bot 출처](pets/mori-bot/ATTRIBUTION.md), [앱 아이콘 출처](assets/ATTRIBUTION.md)).
  다시 배포할 때는 저작자 표기, 라이선스 링크, 변경 여부를 함께 적어 주세요.
- 함께 배포하는 제3자 소프트웨어(Python, Qt/PySide6, Pillow, PyInstaller 부트로더, Electron, React, Lucide)와
  Pretendard 글꼴은 각자의 라이선스를 따릅니다. 목록은 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)에 있고,
  원문은 설치 폴더의 `licenses`, `settings-ui/licenses`, `PRETENDARD_OFL.txt`에 있습니다.

배포 준비 상태와 남은 일은 [RELEASE_READINESS.md](RELEASE_READINESS.md)에 있습니다.
