"""Offline Qwen inference using the executables next to the portable editor."""

import json
import os
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1] / "vendor" / "qwen"
WEIGHTS = "Qwen3.5-4B-Q4_K_M.gguf"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ModelError(ValueError):
    pass


def installed():
    return (ROOT / WEIGHTS).is_file()


def _run(prompt, schema, *, images=None):
    with tempfile.TemporaryDirectory(prefix="yehyang-model-") as folder:
        work = Path(folder)
        grammar = work / "shape.json"
        grammar.write_text(json.dumps(schema, ensure_ascii=False), encoding="utf-8")
        name = "llama-mtmd-cli.exe" if images else "llama-completion.exe"
        cmd = [str(ROOT / name), "-m", str(ROOT / WEIGHTS), "-ngl", "0",
               "-t", str(min(6, os.cpu_count() or 2)), "-c", "4096", "--offline", "--no-warmup",
               "--temp", "0", "--seed", "31", "-jf", str(grammar)]
        if images:
            cmd += ["--mmproj", str(ROOT / "mmproj-F16.gguf"), "--no-mmproj-offload",
                    "--image-min-tokens", "1024", "--image", str(images), "-p", prompt, "-n", "64"]
        else:
            src = work / "input.txt"
            src.write_text(prompt, encoding="utf-8")
            cmd += ["--no-conversation", "--no-display-prompt", "--no-escape", "-f", str(src), "-n", "220"]
        try:
            run = subprocess.run(cmd, cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, timeout=240,
                                 check=False, creationflags=NO_WINDOW)
        except subprocess.TimeoutExpired as exc:
            raise ModelError("이 PC에서 AI 응답 시간이 길어져 중단했습니다. 편집 내용은 보존했습니다.") from exc
        except OSError as exc:
            raise ModelError("내장 AI를 열 수 없습니다. 설치 ZIP 전체를 풀었는지 확인해 주세요.") from exc
        if run.returncode:
            raise ModelError(f"내장 AI 실행을 마치지 못했습니다. 종료 코드 {run.returncode}.")
        answer = run.stdout.decode("utf-8-sig", "replace").strip()
        answer = answer.removesuffix("[end of text]").strip()
        try:
            return json.loads(answer)
        except ValueError as exc:
            raise ModelError("AI 응답에서 편집할 내용을 확인하지 못했습니다.") from exc


def _object(**props):
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def canonical(system, state):
    data = json.dumps(state, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e")
    prompt = (f"<|im_start|>system\n{system}<|im_end|>\n<|im_start|>user\n{data}<|im_end|>\n"
              "<|im_start|>assistant\n<think>\n\n</think>\n\n")
    return _run(prompt, _object(canonical={"type": "string"}, question={"type": "string"}))


def pick(board, target, count):
    labels = list("ABC"[:count])
    prompt = (f"한 장의 가로 이미지에 후보 {count}장이 왼쪽부터 {', '.join(labels)} 순서로 있다. "
              f"다음 장면을 고른다. 요청: {target}. 사람의 자세와 행동, 주변을 보고 판단한다. "
              "한 장만 맞으면 해당 글자, 없으면 none, 여러 장이 맞으면 ambiguous. JSON의 choice에 답한다.")
    options = [*labels, "none", "ambiguous"]
    data = _run(prompt, _object(choice={"enum": options}), images=board)
    if not isinstance(data, dict) or data.get("choice") not in options:
        raise ModelError("AI가 어떤 장면을 골랐는지 확인하지 못했습니다.")
    return data["choice"]


def motion(board, cue):
    prompt = (f"같은 장면에서 시간 순서대로 뽑은 네 프레임이다. 요청한 동작은 {cue}이다. "
              "한 자세만으로 추측하지 말고 프레임 사이에서 해당 동작이 실제로 보이는지 확인한다. "
              "박수라면 양손이 서로 접근하여 닿았다가 떨어져야 한다. 손 한쪽을 올리는 것은 박수가 아니다. "
              '확실히 보일 때만 JSON {"visible":true}, 아니면 {"visible":false}.')
    data = _run(prompt, _object(visible={"type": "boolean"}), images=board)
    return isinstance(data, dict) and data.get("visible") is True
