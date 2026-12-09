"""Windows DPAPI opens the stored key only for the Windows user who saved it, so a key that will not open must be saved again."""

import ctypes
import http.client
import json
import os
import re
import ssl
import time
from pathlib import Path

PROVIDERS = {
    "openai": {"host": "api.openai.com", "path": "/v1/chat/completions", "model": "gpt-6-luna"},
    "gemini": {"host": "generativelanguage.googleapis.com", "path": "/v1beta/openai/chat/completions",
               "model": "gemini-3.5-flash-lite"},
}
CONFIG_FILE = "cloud-chat.json"
KEY_FILE = "cloud-chat.key"
ENTROPY = "YehyangStudio cloud chat key v1 "
KEY_PREFIXES = {"openai": "sk-", "gemini": "AIza"}
TIMEOUT = 20
RETRY_WAIT = 2
LIMIT = 256 * 1024
SCHEMA = {"type": "object", "properties": {"canonical": {"type": "string"}, "question": {"type": "string"}},
          "required": ["canonical", "question"], "additionalProperties": False}
FALLBACK = " 이번 요청은 PC의 AI로 처리했습니다."


class CloudError(Exception):
    pass


def stored():
    folder = os.environ.get("CHURCH_SETTINGS", "").strip()
    if not folder or not (Path(folder) / KEY_FILE).is_file():
        return None
    folder = Path(folder)
    try:
        config = json.loads((folder / CONFIG_FILE).read_text(encoding="utf-8-sig"))
        provider = config["provider"]
        route = PROVIDERS[provider]
        model = config.get("model") or route["model"]
        secret = (folder / KEY_FILE).read_bytes()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise CloudError("인터넷 AI 설정을 읽지 못했습니다. 파일 → 인터넷 AI 설정에서 다시 저장해 주세요.") from exc
    if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9][\w.\-]{0,63}", model, re.ASCII):
        raise CloudError("인터넷 AI 모델 이름이 올바르지 않습니다. 파일 → 인터넷 AI 설정에서 다시 저장해 주세요.")
    return provider, model, _unprotect(secret, provider)


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _unprotect(secret, provider):
    failure = CloudError("저장된 인터넷 AI 키를 열 수 없습니다. 파일 → 인터넷 AI 설정에서 키를 다시 저장해 주세요.")
    if os.name != "nt" or not secret:
        raise failure
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob),
                                           ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_Blob)]
    crypt32.CryptUnprotectData.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    entropy = (ENTROPY + provider).encode("utf-8")
    source, mix = ctypes.create_string_buffer(secret, len(secret)), ctypes.create_string_buffer(entropy, len(entropy))
    result = _Blob()
    ui_forbidden = 0x1
    if not crypt32.CryptUnprotectData(ctypes.byref(_Blob(len(secret), ctypes.cast(source, ctypes.c_void_p))), None,
                                      ctypes.byref(_Blob(len(entropy), ctypes.cast(mix, ctypes.c_void_p))),
                                      None, None, ui_forbidden, ctypes.byref(result)):
        raise failure
    try:
        key = ctypes.string_at(result.data, result.size).decode("utf-8", "replace").strip()
    finally:
        kernel32.LocalFree(result.data)
    if not re.fullmatch(r"[\x21-\x7e]{8,512}", key):
        raise failure
    return key


def _connect(host):
    return http.client.HTTPSConnection(host, 443, timeout=TIMEOUT, context=ssl.create_default_context())


def _post(route, body, key):
    connection = _connect(route["host"])
    try:
        connection.request("POST", route["path"], body=body,
                           headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, response.read(LIMIT + 1)
    finally:
        connection.close()


def canonical(system, state, *, provider, model, key):
    route = PROVIDERS[provider]
    if any(key.startswith(prefix) for owner, prefix in KEY_PREFIXES.items() if owner != provider):
        raise CloudError("인터넷 AI 설정의 회사와 키가 맞지 않습니다. 파일 → 인터넷 AI 설정에서 회사를 확인해 주세요.")
    body = json.dumps({
        "model": model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": json.dumps(state, ensure_ascii=False)}],
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": "canonical_request", "strict": True, "schema": SCHEMA}},
    }, ensure_ascii=False).encode("utf-8")
    unreachable = "인터넷 AI에 연결하지 못했습니다. 인터넷 연결을 확인해 주세요."
    for attempt in (1, 2):
        try:
            status, data = _post(route, body, key)
        except TimeoutError:
            raise CloudError(f"인터넷 AI가 {TIMEOUT}초 안에 답하지 않았습니다.") from None
        except (ConnectionError, http.client.HTTPException):
            if attempt == 2:
                raise CloudError(unreachable) from None
        except OSError:
            raise CloudError(unreachable) from None
        else:
            if status < 500 or attempt == 2:
                break
        time.sleep(RETRY_WAIT)
    if status in (401, 403) or (status == 400 and b"API key" in data):
        raise CloudError("인터넷 AI가 저장된 키를 받아들이지 않았습니다. 파일 → 인터넷 AI 설정에서 키를 확인해 주세요.")
    if status == 429:
        raise CloudError("인터넷 AI 사용 한도에 걸렸습니다.")
    if status != 200 or len(data) > LIMIT:
        raise CloudError(f"인터넷 AI가 요청을 처리하지 못했습니다 (응답 {status}).")
    try:
        return json.loads(json.loads(data)["choices"][0]["message"]["content"])
    except (ValueError, KeyError, IndexError, TypeError):
        raise CloudError("인터넷 AI의 답을 읽지 못했습니다.") from None
