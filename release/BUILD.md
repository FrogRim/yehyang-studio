# Windows 배포 파일 만들기

현재 검증된 Windows x64 구성으로 릴리스 파일을 만듭니다. `package_portable.py`가 만든 원본 stage를 보관하고, 새 소스와 새 화면 실행 파일을 `package_release.py`에 전달합니다. 릴리스 빌드는 stage 자체를 수정하지 않습니다.

## 준비

필요한 도구는 Windows 10 또는 11, .NET Framework 4.8, Python 3.11 이상, PowerShell과 Ruff입니다. 기존 stage는 `dist/예향Studio-로컬AI`입니다. `bundle-manifest.json`의 모든 파일 해시가 일치해야 빌드가 시작됩니다.

새 개발 PC에서 stage를 만들려면 다음 입력을 준비해야 합니다. 실행 도구와 모델을 임의 버전으로 바꾸지 마세요. 변경한 구성은 통합 시험을 다시 실행해야 합니다.

| 입력 | 고정 버전 또는 해시 |
| --- | --- |
| CPython standalone | x64 3.11.11 |
| FilmCraft ZIP | 0.21.0, `59aa7c7f8e4ad2bb14ce58622b4d22d7ed0142172c5597a6a3f81f6eb20862da` |
| FFmpeg full ZIP | 8.1.1, `49b28c5f16addd40239a66949973458769b7056fb7752c30ac0d53389d09a552` |
| llama.cpp CPU ZIP | b12868, `0e3b26770cf2268a0d4b85f7bf2cbaf66f7604be912f2f61c593e1ec7573121f` |
| Qwen3.5-4B Q4_K_M | `00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4` |
| Qwen 화면 입력 파일 | `cd88edcf8d031894960bb0c9c5b9b7e1fea6ebee02b9f7ce925a00d12891f864` |
| Whisper small Q5_1 | `ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb` |
| Microsoft runtime | x64 CRT와 OpenMP 재배포 DLL |
| Microsoft.Web.WebView2 NuGet | 1.0.4370.26, `1c0dacac84b70109b3fd42f90c53a0ba942abc3a87590d7a4e0ccd86e4a06cf4` |

FilmCraft의 파일별 해시는 `vendor/filmcraft/UPSTREAM.json`에 있습니다. 모델과 llama.cpp를 받는 명령은 `evaluation/Download-Qwen-Test.cmd`에 있습니다. Whisper 실행 파일과 CPython 빌드 입력은 현재 로컬 배포 stage에서 관리합니다. 공개 소스만 복제한 환경에서 모든 바이너리를 자동으로 복원하는 절차는 아직 없습니다.

## 빌드

1. `scripts/Get-TestDependencies.ps1`로 고정된 WebView2 SDK 파일을 `vendor/webview2`에 받고, 백엔드 시험과 Ruff를 실행합니다.
2. 화면 프로그램을 `.work/release/예향Studio.exe`로 빌드합니다.
3. `installer/build.ps1`로 설치 프로그램을 빌드합니다.
4. 아래 명령에서 `--installer`를 실제 빌드한 파일로 지정합니다.

```powershell
python -B package_release.py --version 0.1.0 --app-exe .work/release/예향Studio.exe --installer installer/YehyangStudio-Setup.exe
```

결과는 `dist/releases/v0.1.0`에 생깁니다.

| 파일 | 용도 |
| --- | --- |
| `YehyangStudio-Setup-0.1.0.exe` | 사용자가 처음 받는 설치 파일 |
| `YehyangStudio-Core-0.1.0.zip` | 화면 프로그램, Python과 편집 실행 도구 |
| `install-manifest.json` | 다운로드 주소, 크기, SHA-256과 설치 경로 |
| `SHA256SUMS` | GitHub에 올릴 각 파일의 검증값 |

Qwen과 Whisper 모델, FFmpeg ZIP은 고정된 SHA-256으로 원 제공처에서 받습니다. 2GiB보다 큰 Qwen 모델을 GitHub 릴리스에 다시 올리지 않습니다. 모델이나 외부 파일이 바뀌면 설치 프로그램은 해시 검증에서 중단합니다.

## 확인과 게시

```powershell
python -B -m unittest discover -s release -p "test_*.py" -v
ruff check church tests evaluation package_portable.py package_release.py release
```

새 설치 폴더에서 설치 프로그램을 시험합니다. 이어서 같은 모델을 사용하는 업데이트를 실행해 모델을 다시 받지 않는지 확인합니다. 잘못된 해시와 손상된 ZIP을 주었을 때 기존 설치를 보존하는지도 확인합니다. 실제 영상 편집 시험은 아래 명령으로 실행합니다.

```powershell
python -B evaluation/portable_ai_check.py <설치된-버전-폴더> .work/release-integration
```

시험을 통과한 파일만 GitHub Releases의 해당 버전 태그에 올립니다. 모든 자산을 올린 뒤 공개합니다. `install-manifest.json`의 버전과 다운로드 주소가 태그와 일치해야 합니다. 공개한 버전의 파일을 덮어쓰지 말고, 수정한 배포판에는 새 버전을 사용하세요.

`releases/latest/download/install-manifest.json`은 설치 프로그램이 최신 정식 버전을 확인하는 주소입니다. 시험용 초안 릴리스와 사전 릴리스는 최신 정식 버전으로 사용하지 않습니다.
