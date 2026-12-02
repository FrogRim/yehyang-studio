@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem Only fetch the published Windows CPU test files. Nothing downloaded is launched.
set "assetDir=%USERPROFILE%\Downloads\Yehyang-model-test"
if not exist "%assetDir%\." mkdir "%assetDir%"
if errorlevel 1 goto failed
pushd "%assetDir%" || goto failed
echo Downloading up to 4.72 GB into "%assetDir%".
set "hf=https://huggingface.co/unsloth"
set "gh=https://github.com/ggml-org/llama.cpp/releases/download/b12868"
call :fetch llama-b12868-bin-win-cpu-x64.zip "%gh%/llama-b12868-bin-win-cpu-x64.zip" 0e3b26770cf2268a0d4b85f7bf2cbaf66f7604be912f2f61c593e1ec7573121f || goto failed
call :fetch Qwen3.5-4B-Q4_K_M.gguf "%hf%/Qwen3.5-4B-GGUF/resolve/main/Qwen3.5-4B-Q4_K_M.gguf" 00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4 || goto failed
call :fetch mmproj-F16.gguf "%hf%/Qwen3.5-4B-GGUF/resolve/main/mmproj-F16.gguf" cd88edcf8d031894960bb0c9c5b9b7e1fea6ebee02b9f7ce925a00d12891f864 || goto failed
call :fetch Qwen3.5-2B-Q4_K_M.gguf "%hf%/Qwen3.5-2B-GGUF/resolve/main/Qwen3.5-2B-Q4_K_M.gguf" aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223 || goto failed
echo.
echo Ready. All four files passed SHA-256 verification.
popd
pause
exit /b 0

:fetch
set "assetName=%~1"
set "assetUrl=%~2"
set "assetHash=%~3"
if exist "%assetName%" (
    call :verify "%assetName%" || exit /b 1
    echo Verified existing %assetName%.
    exit /b 0
)
echo.
echo Downloading %assetName% ...
if exist "%assetName%.partial" (
    call :verify "%assetName%.partial" >nul 2>&1 && goto promote
)
curl.exe --fail --location --retry 3 --continue-at - --output "%assetName%.partial" "%assetUrl%"
if errorlevel 1 exit /b 1
call :verify "%assetName%.partial" || exit /b 1
:promote
ren "%assetName%.partial" "%assetName%" || exit /b 1
echo Verified %assetName%.
exit /b 0

:verify
certutil.exe -hashfile "%~1" SHA256 | findstr.exe /I /X /C:"%assetHash%" >nul
if not errorlevel 1 exit /b 0
echo SHA-256 check failed for "%assetDir%\%~1". See the file before retrying.
exit /b 1

:failed
echo.
echo Download or verification stopped. Completed files are kept. Rerun to resume an interrupted transfer.
pause
exit /b 1
