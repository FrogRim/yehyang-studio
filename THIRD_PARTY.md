# 외부 소프트웨어

예향Studio의 MIT 라이선스는 자체 소스에 적용됩니다. 아래 소프트웨어와 모델에는 각각의 조건이 적용됩니다. 라이선스 전문과 저작권 고지는 설치된 폴더에도 포함합니다.

| 구성 요소 | 버전 또는 파일 | 라이선스와 고지 | 원본 |
| --- | --- | --- | --- |
| FilmCraft | 0.21.0, commit `1d72183dba1a424c16404741982472f98e294253` | MIT 또는 Apache-2.0, `vendor/filmcraft/LICENSE-*`와 `NOTICE` | [소스](https://github.com/storytold/filmcraft/tree/1d72183dba1a424c16404741982472f98e294253) |
| FilmCraft 포함 글꼴 | 원본 릴리스에 포함된 글꼴 | `vendor/filmcraft/OFL-*.txt` | [FilmCraft](https://github.com/storytold/filmcraft) |
| CPython | 3.11.11, x64 | Python Software Foundation, `licenses/Python-LICENSE.txt` | [소스](https://github.com/python/cpython/tree/v3.11.11), [빌드 도구](https://github.com/astral-sh/python-build-standalone) |
| Qwen | Qwen3.5-4B, Q4_K_M와 F16 projector | Apache-2.0, `vendor/qwen/LICENSE-Qwen.txt` | [원 모델](https://huggingface.co/Qwen/Qwen3.5-4B), [고정 GGUF 변환본](https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/tree/b0bd07786f94b700012140fd9263b2de83d4f97b) |
| llama.cpp | b12868, CPU x64 | MIT, `vendor/qwen/LICENSE-llama.cpp.txt` | [릴리스](https://github.com/ggml-org/llama.cpp/releases/tag/b12868) |
| LLVM OpenMP | llama.cpp CPU 릴리스에 포함된 파일 | `vendor/qwen/LICENSE-LLVM-OpenMP` | [LLVM](https://github.com/llvm/llvm-project) |
| Whisper 모델 | 다국어 small Q5_1, 190,085,487 바이트 | MIT, `vendor/whisper/LICENSE-Whisper.txt` | [OpenAI Whisper](https://github.com/openai/whisper), [고정 모델 파일](https://huggingface.co/ggerganov/whisper.cpp/blob/0b364b566045a405be7225ee1e415a073e04da77/ggml-small-q5_1.bin) |
| whisper.cpp, ggml | 초기 배포판에서 시험한 Windows 실행 파일 | MIT, `vendor/whisper/LICENSE-ggml.txt` | [whisper.cpp](https://github.com/ggml-org/whisper.cpp), [ggml](https://github.com/ggml-org/ggml) |
| FFmpeg | Gyan 8.1.1 full build | GPL-3.0, 내려받은 배포판의 `LICENSE`와 `README.txt` | [공식 빌드](https://github.com/GyanD/codexffmpeg/releases/tag/8.1.1), [FFmpeg 소스](https://github.com/FFmpeg/FFmpeg/commit/239f2c733d) |
| Microsoft Edge WebView2 SDK | 1.0.4370.26, `Microsoft.Web.WebView2.Core.dll`, `Microsoft.Web.WebView2.Wpf.dll`, x64 `WebView2Loader.dll` | BSD 형식의 Microsoft 라이선스, `licenses/WebView2-SDK-LICENSE.txt`와 `WebView2-SDK-NOTICE.txt` | [NuGet 패키지](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.4370.26) |
| Microsoft Visual C++ Runtime | x64 CRT와 OpenMP 재배포 파일 | Microsoft 재배포 조건 | [Microsoft 안내](https://learn.microsoft.com/cpp/windows/redistributing-visual-cpp-files) |

whisper.cpp 실행 파일의 정확한 원본 릴리스 버전은 아직 확인하지 못했습니다. 현재 배포 파일과 모델의 해시는 패키지 검증에 사용합니다. 파일을 교체할 때에는 음성 인식과 내보내기를 다시 시험해야 합니다.

설치 프로그램은 FFmpeg의 공식 ZIP을 Gyan의 GitHub 릴리스에서 직접 받습니다. 예향Studio의 core ZIP에는 FFmpeg 실행 파일을 넣지 않습니다. 설치된 `licenses/FFmpeg-build-and-source.txt`에는 해당 빌드의 설정과 구성 요소별 소스 식별자가 있습니다.

예배 영상은 PC에 설치된 Microsoft Edge WebView2 런타임에서 유튜브의 공식 퍼가기 재생기(IFrame Player API)로 재생합니다. 예향Studio는 유튜브 영상을 내려받거나 저장하지 않고, 광고를 가리지 않습니다. 목록에 넣을 때 영상 제목을 유튜브의 공개 oEmbed 주소에서 가져옵니다. WebView2 런타임은 이 배포판에 포함하지 않습니다.

예향Studio의 프로그램 이름과 아이콘은 FilmCraft 및 ArtCraft의 상표나 로고를 대신하지 않습니다. 운영체제에 설치된 글꼴은 이 저장소와 설치 파일에 복사하지 않습니다.
