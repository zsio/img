import argparse
import base64
import getpass
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from PIL import Image

GOOGLE = "gemini-nano-banana-3"
OPENAI = ["gpt-image-2.5-flare", "gpt-image-2.5-sunburst"]


class InputError(Exception):
    pass


def require(ok, message):
    if not ok:
        raise InputError(message)


def preferred_model(models):
    """Choose only from authorized, enabled aliases."""

    def rank(model):
        upstream = model.get("upstream", "")
        if upstream in OPENAI:
            return OPENAI.index(upstream)
        if model.get("owned_by") == "openai":
            return len(OPENAI)
        return len(OPENAI) + 1

    require(models, "没有可用的授权模型，请联系管理员")
    return min(models, key=rank)["id"]


def run(a):
    mode = a.mode
    team = mode == "team"
    google = mode.endswith("google")
    mock = mode.startswith("mock-")
    path = Path.home() / ".config" / "img" / (mode + ".json")
    cfg = {}
    if (
        path.exists()
        and not mock
        and not (team and os.getenv("IMG_TEAM_KEY") and os.getenv("IMG_TEAM_URL"))
    ):
        require(
            path.is_file()
            and not path.is_symlink()
            and (os.name == "nt" or not path.stat().st_mode & 0o077),
            "配置文件需要 chmod 600",
        )
        cfg = json.loads(path.read_text())
    env = "IMG_" + mode.upper().replace("-", "_")
    key = "mock-only" if mock else os.getenv(env + "_KEY", cfg.get("key", ""))
    project = (
        "demo"
        if mock
        else a.project or os.getenv("IMG_GOOGLE_PROJECT", cfg.get("project", ""))
    )
    gateway = (a.gateway or os.getenv("IMG_TEAM_URL", cfg.get("gateway", ""))).rstrip(
        "/"
    )
    if team and a.gateway and a.cmd != "login" and os.getenv("IMG_TEAM_KEY"):
        require(
            gateway == os.getenv("IMG_TEAM_URL", "").rstrip("/"),
            "环境密钥必须配合原网关使用",
        )
    if team and gateway:
        url = urlsplit(gateway)
        require(
            url.hostname
            and not url.username
            and not url.password
            and not url.path
            and not url.query
            and not url.fragment
            and (
                url.scheme == "https"
                or url.scheme == "http"
                and url.hostname in ("127.0.0.1", "localhost")
            ),
            "网关请填 HTTPS 根地址或本机地址",
        )
        if (
            cfg.get("gateway")
            and gateway != cfg["gateway"]
            and a.cmd != "login"
            and not os.getenv("IMG_TEAM_KEY")
        ):
            raise InputError("切换网关请重新 login")
    if google and project:
        require(re.fullmatch("[a-z0-9-]{1,63}", project), "项目 ID 无效")
    if a.cmd == "login":
        require(
            not mock and (not team or gateway) and (not google or project),
            "检查模式、网关或项目参数",
        )
        require(sys.stdin.isatty(), "请在交互终端登录")
        key = getpass.getpass("Key: ")
        require(
            key and team == bool(re.fullmatch("img_[a-f0-9]{64}", key)),
            "密钥类型不匹配",
        )
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
            json.dump(
                dict(
                    key=key,
                    **(
                        {"gateway": gateway}
                        if team
                        else {"project": project}
                        if google
                        else {}
                    ),
                ),
                f,
            )
        os.replace(f.name, path)
        return {"saved": mode}
    ready = bool(
        key
        and (not team or gateway and re.fullmatch("img_[a-f0-9]{64}", key))
        and (not google or project)
    )
    if a.cmd == "doctor":
        return {"mode": mode, "configured": ready, "network": False}
    if not team and a.cmd == "models":
        return {"local_catalog": [GOOGLE] if google else OPENAI}
    require(team or a.cmd not in ("quota", "usage"), "用量和额度仅适用于团队网关")
    require(ready or getattr(a, "dry_run", False), "请先 login")
    base = (
        "http://127.0.0.1:8790"
        if mock
        else gateway
        if team
        else "https://aiplatform.googleapis.com"
        if google
        else "https://api.openai.com"
    )
    headers = {"x-goog-api-key": key} if google else {"Authorization": "Bearer " + key}
    with httpx.Client(
        base_url=base or "http://localhost",
        headers=headers,
        timeout=170,
        trust_env=False,
        follow_redirects=False,
    ) as client:
        if a.cmd in ("models", "quota", "usage"):
            r = client.get("/v1/" + a.cmd)
            require(r.is_success, f"HTTP {r.status_code}")
            return r.json()
        if a.model is None:
            if not team:
                a.model = GOOGLE if google else OPENAI[0]
            elif not a.dry_run:
                r = client.get("/v1/models")
                require(r.is_success, f"HTTP {r.status_code}，无法查询可用模型")
                a.model = preferred_model(r.json()["data"])
        require(team or a.model in ([GOOGLE] if google else OPENAI), "模型和模式不匹配")
        sources = ([a.source] if a.cmd == "edit" else []) + a.ref
        require(
            len(sources) <= 3 and (not a.mask or sources), "最多三张输入，蒙版需要底图"
        )
        require(
            not google or not (a.mask or a.quality or a.n > 1),
            "Google 仅支持单张，暂不支持 quality 或蒙版",
        )
        files = []
        for i, name in enumerate(sources + ([a.mask] if a.mask else [])):
            mask = i == len(sources)
            require(Path(name).stat().st_size <= 3 * 1024**2, "文件超过限制")
            raw = Path(name).read_bytes()
            with Image.open(io.BytesIO(raw)) as im:
                require(
                    im.format == "PNG" and max(im.size) <= 4096,
                    "请使用不超过 4096 边长的 PNG",
                )
                if not i:
                    dims = im.size
                if mask:
                    require(
                        im.size == dims and "A" in im.getbands(),
                        "蒙版需同尺寸且包含 alpha",
                    )
                im.verify()
            files.append(
                ("mask" if mask else "image[]", ("input.png", raw, "image/png"))
            )
        require(sum(len(v[1]) for _, v in files) < 3 * 1024**2 - 16384, "输入过大")
        dest = Path(a.output)
        paths = (
            [dest]
            if a.n == 1
            else [dest.with_name(f"{dest.stem}-{i + 1}.png") for i in range(a.n)]
        )
        require(
            dest.suffix.lower() == ".png"
            and all(not p.exists() and not p.is_symlink() for p in paths),
            "请使用未占用的 PNG 路径",
        )
        require(a.prompt.strip() and len(a.prompt) <= 4000, "提示词长度需为 1–4000")
        if a.dry_run:
            return dict(
                mode=mode,
                model=a.model or "auto (GPT Image 优先，执行时按授权选择)",
                inputs=len(files),
                size=a.size,
                outputs=list(map(str, paths)),
                dry_run=True,
            )
        dest.parent.mkdir(parents=True, exist_ok=True)
        params = dict(
            model=a.model, prompt=a.prompt, size=a.size, n=a.n, background=a.background
        )
        if a.quality:
            params["quality"] = a.quality
        if not team:
            params.update(output_format="png", quality=a.quality or "medium")
        if team:
            client.headers["Idempotency-Key"] = a.request_id
        if google:
            parts = [{"text": a.prompt}] + [
                {
                    "inlineData": {
                        "mimeType": "image/png",
                        "data": base64.b64encode(v[1]).decode(),
                    }
                }
                for _, v in files
            ]
            image = dict(
                imageSize="1K",
                aspectRatio={
                    "1024x1024": "1:1",
                    "1536x1024": "3:2",
                    "1024x1536": "2:3",
                }[a.size],
                background=a.background.upper(),
                imageOutputOptions={"mimeType": "image/png"},
            )
            r = client.post(
                f"/v1/projects/{project}/locations/global/publishers/google/models/{GOOGLE}:generateContent",
                json=dict(
                    contents=[dict(role="user", parts=parts)],
                    generationConfig=dict(
                        responseModalities=["IMAGE"], imageConfig=image
                    ),
                ),
            )
        elif files:
            r = client.post("/v1/images/edits", data=params, files=files)
        else:
            r = client.post("/v1/images/generations", json=params)
        if team:
            a.server_id = r.headers.get("x-request-id")
        if not r.is_success:
            messages = {
                400: "请检查图片、蒙版和模型参数",
                401: "密钥无效",
                403: "检查 IP、模型权限和启用状态",
                409: "请求重复或日期已变更，请先核账",
                413: "输入过大",
                429: "已达限额或配置已变更",
                502: "上游异常，请先查 usage，勿自动重试",
            }
            raise InputError(
                f"HTTP {r.status_code}，{messages.get(r.status_code, '请先核查用量和权限')}"
            )

        out = r.json()
        data = (
            [
                blob["data"]
                for candidate in (out.get("candidates") or [])[:1]
                for p in candidate.get("content", {}).get("parts", [])
                if not p.get("thought")
                and (blob := p.get("inlineData") or p.get("inline_data"))
                and blob.get("data")
            ]
            if google
            else [d["b64_json"] for d in out["data"]]
        )
        require(0 < len(data) <= len(paths), "返回数量异常，请核账")
        results = []
        for p, b64 in zip(paths, data):
            raw = base64.b64decode(b64, validate=True)
            with Image.open(io.BytesIO(raw)) as im:
                require(im.format == "PNG", "返回格式异常")
                im.load()
                results.append(
                    dict(
                        path=str(p),
                        size=im.size,
                        transparent="A" in im.getbands()
                        and im.getchannel("A").getextrema()[0] < 255,
                    )
                )
            with p.open("xb") as f:
                f.write(raw)
        return dict(
            model=a.model,
            files=results,
            partial=len(results) != a.n,
            request_id=r.headers.get("x-request-id"),
            tokens=out.get("usage", {}).get(
                "total_tokens", out.get("usageMetadata", {}).get("totalTokenCount")
            ),
        )


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ["login", "doctor", "models", "quota", "usage", "generate", "edit"]:
        p = sub.add_parser(name)
        p.add_argument(
            "--mode",
            choices=["team", "google", "openai", "mock-google", "mock-openai"],
            default="team",
        )
        p.add_argument("--json", action="store_true")
        p.add_argument("--gateway")
        p.add_argument("--project")
        if name not in ("generate", "edit"):
            continue
        if name == "edit":
            p.add_argument("source")
        p.add_argument("-p", "--prompt", required=True)
        p.add_argument("-m", "--model", help="模型别名或直连 ID，省略时优先 GPT Image")
        p.add_argument("-o", "--output", required=True)
        p.add_argument("--ref", action="append", default=[])
        p.add_argument("--mask")
        p.add_argument(
            "--size",
            choices=["1024x1024", "1536x1024", "1024x1536"],
            default="1024x1024",
        )
        p.add_argument("--quality", choices=["low", "medium", "high"])
        p.add_argument(
            "--background", choices=["auto", "opaque", "transparent"], default="auto"
        )
        p.add_argument("-n", type=int, choices=[1, 2], default=1)
        p.add_argument("--request-id", default=str(uuid.uuid4()))
        p.add_argument("--dry-run", action="store_true")
    a = parser.parse_args()
    try:
        if hasattr(a, "request_id"):
            require(
                re.fullmatch("[a-zA-Z0-9_.:-]{1,128}", a.request_id), "请求 ID 格式错误"
            )
        print(json.dumps(run(a), ensure_ascii=False, indent=None if a.json else 2))
    except Exception as e:
        msg = (
            str(e)
            if isinstance(e, InputError)
            else "请求或文件处理失败，请核账后再操作"
        )
        print(
            json.dumps(
                dict(
                    error=msg,
                    request_id=getattr(a, "server_id", None),
                    idempotency_sha256=hashlib.sha256(a.request_id.encode()).hexdigest()
                    if a.mode == "team" and hasattr(a, "request_id")
                    else None,
                ),
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        sys.exit(1)
