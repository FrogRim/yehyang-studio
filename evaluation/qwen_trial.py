"""Run model inference offline. Each call keeps the exact request, stdout and stderr."""

import argparse
import json
import subprocess
import time
from pathlib import Path

from qwen_cases import CASES

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / ".work" / "qwen-trial"
MODEL_DIR = Path.home() / "Downloads" / "Yehyang-model-test"
RUNTIME = WORK / "runtime-b12868"
STRING = {"type": "string"}
NUMBER = {"type": "number"}


def enum(*options):
    return {"enum": list(options)}


def fields(**items):
    return {"type": "object", "properties": items, "required": list(items),
            "additionalProperties": False}


TOOLS = [
    fields(op=enum("extend_head", "extend_tail", "shorten_head", "shorten_tail"), clip=STRING, seconds=NUMBER),
    fields(op=enum("find_scene"), phrase=STRING, visual=STRING),
    fields(op=enum("keep_from_scene", "keep_until_scene")),
    fields(op=enum("music_fade_in", "music_fade_out"), music=STRING, seconds=NUMBER),
    fields(op=enum("choose"), number={"type": "integer"}),
    fields(op=enum("captions"), version=enum("previous", "candidate")),
    fields(op=enum("ask")),
]
SCHEMA = fields(steps={"type": "array", "items": {"oneOf": TOOLS}, "minItems": 1, "maxItems": 5})
VISION_SCHEMA = fields(choice=enum("A", "B", "C", "none", "ambiguous"))
SYSTEM = """한국어 영상 편집기의 편집 계획을 JSON으로 작성한다. 요청의 모든 변경과 제한을 순서대로 읽는다.
형식 {"steps":[...]} . 아래 도구에서 요청한 작업만 고른다.
extend_head / extend_tail 은 자른 시작 / 끝을 복원한다. shorten_head / shorten_tail 은 시작 / 끝을 더 자른다. 인자는 clip(상태의 ID), seconds(양수).
find_scene 은 발화 뒤에 나오는 시각적 동작을 찾는다. phrase는 인용한 발화 원문, visual은 화면에서 확인할 동작이나 모습이다. 실제 시각 계산은 도구가 한다.
keep_from_scene 은 찾은 지점부터 끝까지 남긴다. keep_until_scene 은 처음부터 그 지점까지만 남긴다. 인자는 없다.
music_fade_in / music_fade_out 은 배경 음악을 서서히 켜거나 끈다. 인자는 music(ID), seconds.
choose 는 미리 본 후보를 고른다. number는 상태에 있는 1부터 시작하는 정수이다. captions 는 자막 버전을 선택한다. version은 previous(이전 확정본) 또는 candidate(고른 후보).
각 단계에는 op와 해당 단계의 인자만 쓴다. 명시적으로 그대로 두라는 클립 끝에는 추가 작업을 하지 않는다.
선택한 장면과 마지막으로 편집한 장면은 다를 수 있다. 방금 또는 아까 자른 장면은 last_trim에서만 찾는다. 존재하지 않는 이력, 후보, 음악이나 버전이 필요하면 {"steps":[{"op":"ask"}]}만 반환한다."""


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def chatml(message, state):
    card = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    return (f"<|im_start|>system\n{SYSTEM}<|im_end|>\n<|im_start|>user\n"
            f"편집 상태 {card}\n요청 {message}<|im_end|>\n"
            "<|im_start|>assistant\n<think>\n\n</think>\n\n")


def parse_output(raw):
    answer = raw.decode("utf-8-sig").strip()
    # The native frontends may print an EOS marker or the performance separator.
    for marker in ("[end of text]", "<|im_end|>", "<|endoftext|>"):
        if answer.endswith(marker):
            answer = answer[:-len(marker)].strip()
    return json.loads(answer)


def infer(folder, size, prompt, *, image=None, minimum_image_tokens=None, runtime=RUNTIME, models=MODEL_DIR):
    folder.mkdir(parents=True, exist_ok=True)
    inp, schema = folder / "prompt.txt", folder / "schema.json"
    inp.write_text(prompt, encoding="utf-8")
    save(schema, SCHEMA if image is None else VISION_SCHEMA)
    exe = "llama-completion.exe" if image is None else "llama-mtmd-cli.exe"
    command = [str(runtime / exe), "-m", str(models / f"Qwen3.5-{size}-Q4_K_M.gguf"),
               "-ngl", "0", "-t", "6", "-c", "4096", "-n", "170" if image is None else "35",
               "--offline", "--no-warmup", "--temp", "0", "--seed", "31", "-jf", str(schema)]
    if image is None:
        command += ["--no-conversation", "--no-display-prompt", "--no-escape", "-f", str(inp)]
    else:
        command += ["--mmproj", str(models / "mmproj-F16.gguf"), "--no-mmproj-offload",
                    "--image", str(image), "-p", prompt]
        if minimum_image_tokens is not None:
            command += ["--image-min-tokens", str(minimum_image_tokens)]
    save(folder / "argv.json", command)
    started = time.perf_counter()
    try:
        res = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=180, check=False,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out, err, code = res.stdout, res.stderr, res.returncode
    except subprocess.TimeoutExpired as exc:
        out, err, code = exc.stdout or b"", exc.stderr or b"", "timeout"
    elapsed = round(time.perf_counter() - started, 3)
    (folder / "stdout.txt").write_bytes(out)
    (folder / "stderr.txt").write_bytes(err)
    result = {"seconds": elapsed, "returncode": code, "output": None}
    try:
        if code != 0:
            raise ValueError(f"native process {code}: {err.decode('utf-8', 'replace')[-600:]}")
        result["output"] = parse_output(out)
    except (ValueError, UnicodeError) as exc:
        result["error"] = str(exc)
    save(folder / "result.json", result)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", type=Path, default=MODEL_DIR)
    parser.add_argument("--runtime", type=Path, default=RUNTIME)
    parser.add_argument("--sizes", nargs="+", choices=["4B", "2B"], default=["4B", "2B"])
    parser.add_argument("--cases", nargs="*", default=[])
    parser.add_argument("--out", type=Path, default=WORK / "first-pass")
    opt = parser.parse_args()
    for case in CASES:
        if opt.cases and case.key not in opt.cases:
            continue
        for size in opt.sizes:
            outcome = infer(opt.out / size / case.key, size, chatml(case.message, case.state),
                            runtime=opt.runtime, models=opt.models)
            print(size, case.key, json.dumps(outcome, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
