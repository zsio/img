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
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from PIL import Image

GOOGLE = "gemini-nano-banana-3"
OPENAI = [
    "gpt-image-2.6-flare",
    "gpt-image-2.6-sunburst",
    "gpt-image-2.5-flare",
    "gpt-image-2.5-sunburst",
]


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


RATIOS = {"1024x1024": "1:1", "1536x1024": "3:2", "1024x1536": "2:3"}


def compatible(a, model, fmt):
    if model == GOOGLE:
        return fmt in ("png", "jpeg", "svg") and not (
            a.quality
            or a.complexity
            or a.mask
            or a.markup
            or a.output_compression is not None
            or (a.n > 1 and a.task != "layers")
        )
    if (
        model not in OPENAI
        or a.resolution
        or a.aspect_ratio
        or a.binary_mask
        or a.task
        or a.thinking
    ):
        return False
    return not (fmt in ("gif", "svg") or a.complexity) or "2.6" in model


def prepare(a, fmt):
    if a.task == "layers":
        require(
            2 <= a.n <= 5 and fmt == "png" and a.background == "auto",
            "分层请指定 -n 2 至 5，输出 PNG，背景为 auto",
        )
        a.prompt = (
            f"Return exactly {a.n} separate aligned PNG layers back to front, opaque background first, transparent foregrounds, no montage. "
            + a.prompt
        )
    if a.task == "upscale":
        require(
            a.cmd == "edit"
            and not a.prompt
            and not a.ref
            and a.resolution in ("2K", "4K", "8K")
            and a.background == "auto"
            and not a.aspect_ratio
            and fmt == "png",
            "放大需要一张底图、PNG 输出和 --resolution 2K/4K/8K，省略提示词",
        )
    else:
        require(
            a.prompt.strip() and len(a.prompt) <= 32000, "请输入 1–32000 字符的提示词"
        )
    require(
        not a.binary_mask
        or not (
            a.task or a.resolution or a.aspect_ratio or a.background == "transparent"
        ),
        "黑白蒙版按原图尺寸编辑，不能指定分辨率或任务",
    )
    require(
        fmt in ("png", "webp") or a.background != "transparent",
        "透明背景需要 PNG 或 WebP",
    )
    require(
        a.output_compression is None
        or (fmt in ("jpeg", "webp") and 0 <= a.output_compression <= 100),
        "压缩参数仅限 JPEG/WebP，范围 0–100",
    )
    require(
        fmt == "gif" or (a.frame_count is None and a.frame_duration_ms is None),
        "帧参数仅用于 GIF",
    )
    guide = a.mask or a.binary_mask or a.markup
    if fmt == "gif":
        require(
            not guide
            and 2 <= a.frame_count <= 16
            and 20 <= a.frame_duration_ms <= 2000,
            "GIF 需 2–16 帧，每帧 20–2000 毫秒，不支持蒙版或标注",
        )
    if fmt == "svg":
        require(
            a.n == 1 and not guide and not a.task and a.background == "auto",
            "SVG 仅支持单张、自动背景，不带蒙版或标注",
        )
    if a.size != "auto":
        require(
            re.fullmatch(r"[1-9]\d{1,3}x[1-9]\d{1,3}", a.size), "尺寸示例 1024x1024"
        )
        w, h = map(int, a.size.split("x"))
        require(262144 <= w * h <= 8294400 and max(w, h) <= 8 * min(w, h), "尺寸超限")
        if a.mode.endswith("openai"):
            require(
                not (w % 16 or h % 16)
                and max(w, h) <= 3840
                and max(w, h) <= 3 * min(w, h)
                and (fmt == "gif" or w * h >= 655360),
                "GPT 尺寸不符合像素或比例要求",
            )
        elif a.mode.endswith("google"):
            require(
                w * h <= 4194304 and (not a.resolution or a.size in RATIOS),
                "Google 自定义尺寸与分辨率冲突或超限",
            )
    require(not a.aspect_ratio or a.size == "auto", "--aspect-ratio 需要 --size auto")
    require(a.task != "upscale" or a.size == "auto", "放大时使用 --size auto")


def google_payload(a, files, fmt):
    parts = []
    for i, (key, (_, raw, mime)) in enumerate(files):
        part = {
            "inlineData": {"mimeType": mime, "data": base64.b64encode(raw).decode()}
        }
        if a.binary_mask and (not i or key == "binary_mask"):
            part["imageMetadata"] = {
                "referenceType": "MASK" if key == "binary_mask" else "BASE_IMAGE"
            }
        parts.append(part)
    if a.prompt:
        parts.append({"text": a.prompt})
    ratio = a.aspect_ratio or RATIOS.get(a.size)
    image = {
        "imageSize": a.resolution or ("1K" if ratio or a.size == "auto" else a.size)
    }
    if ratio:
        image["aspectRatio"] = ratio
    if fmt == "svg":
        image["task"] = "SVG_LAYERING"
    elif a.task == "upscale":
        image["task"] = "UPSCALE"
    else:
        image.update(
            background=a.background.upper(),
            imageOutputOptions={"mimeType": "image/" + fmt},
        )
    cfg = {
        "imageConfig": image,
        "responseModalities": ["TEXT", "IMAGE"]
        if fmt == "svg" or a.binary_mask or a.task == "layers"
        else ["IMAGE"],
    }
    if a.thinking:
        cfg["thinkingConfig"] = {"thinkingLevel": a.thinking.upper()}
    return dict(contents=[dict(role="user", parts=parts)], generationConfig=cfg)


def inspect_image(raw, fmt, path):
    result = {"path": str(path), "format": fmt}
    if fmt == "svg":
        text = raw.decode("utf-8-sig")
        require(
            not re.search(r"<!DOCTYPE|<!ENTITY|<\?xml-stylesheet", text, re.I),
            "SVG 包含外部声明",
        )
        root = ET.fromstring(text)
        require(root.tag.split("}")[-1] == "svg", "SVG 格式异常")
        for el in root.iter():
            require(
                el.tag.split("}")[-1].lower()
                not in (
                    "script",
                    "foreignobject",
                    "iframe",
                    "object",
                    "embed",
                    "animate",
                    "set",
                ),
                "SVG 含活动内容",
            )
            for k, v in el.attrib.items():
                key = k.split("}")[-1].lower()
                require(
                    not key.startswith("on")
                    and (
                        key not in ("href", "src")
                        or v.startswith(
                            (
                                "#",
                                "data:image/png;base64,",
                                "data:image/jpeg;base64,",
                                "data:image/webp;base64,",
                            )
                        )
                    ),
                    "SVG 含外链或事件",
                )
        result["viewBox"] = root.get("viewBox")
        return result
    with Image.open(io.BytesIO(raw)) as im:
        require(im.format == fmt.upper(), "返回格式异常")
        im.load()
        result.update(
            size=im.size,
            transparent="A" in im.getbands()
            and im.getchannel("A").getextrema()[0] < 255,
        )
        if fmt == "gif":
            require(im.is_animated, "返回的是静态 GIF")
            delays = []
            for i in range(im.n_frames):
                im.seek(i)
                im.load()
                delays.append(im.info.get("duration"))
            result.update(frames=im.n_frames, frame_duration_ms=delays)
    return result


def native_request(client, a, google, project):
    """Direct-only escape hatch for provider JSON features, including SSE."""
    body = json.loads(Path(a.body).read_text(encoding="utf-8"))
    require(isinstance(body, dict), "请求体必须是 JSON 对象")
    require(
        not {"api_key", "headers", "authorization", "base_url"}.intersection(
            k.lower() for k in body
        ),
        "请求体中不要放凭证或连接配置",
    )
    if google:
        require(
            a.operation in ("generateContent", "streamGenerateContent")
            and body.get("contents"),
            "请检查 Google 方法和 contents",
        )
        streaming = a.operation == "streamGenerateContent"
        endpoint = (
            f"/v1/projects/{project}/locations/global/publishers/google/models/{GOOGLE}:{a.operation}"
            + ("?alt=sse" if streaming else "")
        )
        model = GOOGLE
    else:
        require(
            a.operation in ("generate", "edit") and body.get("model") in OPENAI,
            "请指定 GPT 图片模型和正确的方法",
        )
        model = body["model"]
        endpoint = "/v1/images/" + (
            "generations" if a.operation == "generate" else "edits"
        )
        streaming = body.get("stream", False)
        require(isinstance(streaming, bool), "stream 应为布尔值")
    dest = Path(a.output)
    require(
        dest.suffix == (".sse" if streaming else ".json")
        and not dest.exists()
        and not dest.is_symlink(),
        "请使用未占用的 .json 路径，流式响应使用 .sse",
    )
    info = dict(
        mode=a.mode,
        model=model,
        operation=a.operation,
        stream=streaming,
        output=str(dest),
        dry_run=a.dry_run,
    )
    if a.dry_run:
        return info
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "xb", opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
        with client.stream("POST", endpoint, json=body) as r:
            require(r.is_success, f"HTTP {r.status_code}，请先核账，勿自动重试")
            info["request_id"] = r.headers.get("x-request-id")
            for chunk in r.iter_bytes():
                f.write(chunk)
            info["bytes"] = f.tell()
    return info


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
        if a.cmd == "native":
            require(not team, "原生 JSON 仅用于个人直连")
            return native_request(client, a, google, project)
        if a.cmd in ("models", "quota", "usage"):
            r = client.get("/v1/" + a.cmd)
            require(r.is_success, f"HTTP {r.status_code}")
            return r.json()
        dest = Path(a.output)
        fmt = dest.suffix[1:].lower()
        if fmt == "jpg":
            fmt = "jpeg"
        require(
            fmt in ("png", "jpeg", "webp", "svg", "gif"),
            "输出扩展名请选择 PNG、JPEG、WebP、SVG 或 GIF",
        )
        if fmt == "gif":
            if a.frame_count is None:
                a.frame_count = 9
            if a.frame_duration_ms is None:
                a.frame_duration_ms = 200
        sources = ([a.source] if a.cmd == "edit" else []) + a.ref
        guide = a.mask or a.binary_mask or a.markup
        require(
            len(sources) <= (14 if google else 16) and (not guide or sources),
            "检查底图和参考图数量",
        )
        files = []
        for i, name in enumerate(sources + ([guide] if guide else [])):
            is_guide = i == len(sources)
            require(
                Path(name).stat().st_size <= (3 if team else 20) * 1024**2,
                "文件超过限制",
            )
            raw = Path(name).read_bytes()
            with Image.open(io.BytesIO(raw)) as im:
                require(
                    im.format in ("PNG", "JPEG", "WEBP") and max(im.size) <= 8192,
                    "输入需要 PNG、JPEG、WebP",
                )
                mime = im.format.lower()
                if not i:
                    dims = im.size
                    if guide:
                        require(im.format == "PNG", "蒙版或标注请搭配 PNG 底图")
                    if a.binary_mask:
                        require(
                            im.width * im.height <= 4194304
                            and im.convert("RGBA").getchannel("A").getextrema()[0]
                            == 255,
                            "黑白蒙版底图须不透明且不超过 2K",
                        )
                        actual = f"{im.width}x{im.height}"
                        require(a.size in (None, actual), "黑白蒙版编辑以原图尺寸输出")
                        a.size = actual
                if is_guide:
                    require(
                        im.format == "PNG" and im.size == dims,
                        "蒙版或标注必须是同尺寸 PNG",
                    )
                    if a.binary_mask:
                        palette = im.convert("RGBA").getcolors(2)
                        require(
                            palette
                            and all(
                                v in ((0, 0, 0, 255), (255, 255, 255, 255))
                                for _, v in palette
                            )
                            and any(v[0] == 255 for _, v in palette),
                            "蒙版需为纯黑白 PNG，白色为编辑区",
                        )
                    else:
                        require(
                            "A" in im.getbands()
                            and im.getchannel("A").getextrema()[0] < 255,
                            "蒙版或标注需包含透明像素",
                        )
                im.load()
            field = (
                ("binary_mask" if a.binary_mask else "markup" if a.markup else "mask")
                if is_guide
                else "image[]"
            )
            files.append((field, ("input." + mime, raw, "image/" + mime)))
        if team:
            require(
                sum(len(v[1]) for _, v in files) < 3 * 1024**2 - 16384, "团队输入过大"
            )
        if a.binary_mask:
            files.insert(1, files.pop())
        a.size = a.size or (
            "auto"
            if a.aspect_ratio or a.task == "upscale" or (fmt == "gif" and not team)
            else "1024x1024"
        )
        prepare(a, fmt)
        if not team:
            a.model = a.model or (GOOGLE if google else OPENAI[0])
            require(
                a.model in ([GOOGLE] if google else OPENAI)
                and compatible(a, a.model, fmt),
                "当前模型不支持该组合",
            )
        elif not a.dry_run:
            r = client.get("/v1/models")
            require(r.is_success, f"HTTP {r.status_code}，无法查询可用模型")
            choices = [
                m
                for m in r.json()["data"]
                if (not a.model or m["id"] == a.model)
                and compatible(a, m["upstream"], fmt)
                and fmt in m.get("formats", ["png"])
            ]
            require(choices, "没有支持此请求的授权渠道，请检查模型、格式及参数")
            a.model = preferred_model(choices)
        paths = (
            [dest]
            if a.n == 1
            else [
                dest.with_name(f"{dest.stem}-{i + 1}{dest.suffix}") for i in range(a.n)
            ]
        )
        require(
            all(not p.exists() and not p.is_symlink() for p in paths),
            "请使用未占用的输出路径",
        )
        params = dict(size=a.size, n=a.n, background=a.background, output_format=fmt)
        for k in (
            "quality",
            "complexity",
            "output_compression",
            "frame_count",
            "frame_duration_ms",
            "thinking",
            "resolution",
            "aspect_ratio",
            "task",
        ):
            v = getattr(a, k)
            if v is not None:
                params[k] = v
        if not team and not google:
            params.setdefault("quality", "medium")
        if a.dry_run:
            return dict(
                mode=mode,
                model=a.model or "auto (按授权与格式选择)",
                inputs=len(files),
                outputs=list(map(str, paths)),
                dry_run=True,
                **params,
            )
        dest.parent.mkdir(parents=True, exist_ok=True)
        params.update(model=a.model, prompt=a.prompt)
        if team:
            client.headers["Idempotency-Key"] = a.request_id
        if google:
            r = client.post(
                f"/v1/projects/{project}/locations/global/publishers/google/models/{GOOGLE}:generateContent",
                json=google_payload(a, files, fmt),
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
                and (
                    fmt != "svg"
                    or blob.get("mimeType", blob.get("mime_type")) == "image/svg+xml"
                )
            ]
            if google
            else [d["b64_json"] for d in out["data"]]
        )
        require(0 < len(data) <= len(paths), "返回数量异常，请核账")
        results = []
        for p, b64 in zip(paths, data):
            raw = base64.b64decode(b64, validate=True)
            results.append(inspect_image(raw, fmt, p))
            with p.open("xb") as f:
                f.write(raw)
        return dict(
            model=a.model,
            files=results,
            partial=len(results) != a.n,
            request_id=r.headers.get("x-request-id"),
            billing=out.get("usage", {}).get("billing") if team else None,
            tokens=out.get("usage", {}).get(
                "total_tokens", out.get("usageMetadata", {}).get("totalTokenCount")
            ),
        )


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in [
        "login",
        "doctor",
        "models",
        "quota",
        "usage",
        "native",
        "generate",
        "edit",
    ]:
        p = sub.add_parser(name)
        p.add_argument(
            "--mode",
            choices=["team", "google", "openai", "mock-google", "mock-openai"],
            default="team",
        )
        p.add_argument("--json", action="store_true")
        p.add_argument("--gateway")
        p.add_argument("--project")
        if name == "native":
            p.add_argument(
                "operation",
                choices=[
                    "generate",
                    "edit",
                    "generateContent",
                    "streamGenerateContent",
                ],
            )
            p.add_argument("--body", required=True, help="个人直连原生 JSON 请求文件")
            p.add_argument("-o", "--output", required=True, help="JSON 或 SSE 响应文件")
            p.add_argument("--dry-run", action="store_true")
        if name not in ("generate", "edit"):
            continue
        if name == "edit":
            p.add_argument("source")
        p.add_argument("-p", "--prompt", default="")
        p.add_argument("-m", "--model", help="模型别名或直连 ID，省略时优先 GPT Image")
        p.add_argument("-o", "--output", required=True)
        p.add_argument("--ref", action="append", default=[])
        guide = p.add_mutually_exclusive_group()
        guide.add_argument("--mask", help="GPT 透明区域编辑")
        guide.add_argument("--binary-mask", help="Banana 黑白 PNG，白色编辑，黑色保留")
        guide.add_argument("--markup", help="GPT 透明标注覆盖层")
        p.add_argument("--size", help="WIDTHxHEIGHT 或 auto")
        p.add_argument(
            "--quality", choices=["low", "medium", "high", "xhigh", "max", "auto"]
        )
        p.add_argument("--complexity", choices=["low", "medium", "high"])
        p.add_argument("--frame-count", type=int)
        p.add_argument("--frame-duration-ms", type=int)
        p.add_argument("--output-compression", type=int)
        p.add_argument("--thinking", choices=["minimal", "medium", "high"])
        p.add_argument("--task", choices=["upscale", "layers"])
        p.add_argument("--resolution", choices=["1K", "2K", "4K", "8K"])
        p.add_argument(
            "--aspect-ratio",
            choices="1:1 3:2 2:3 3:4 1:4 4:1 4:3 4:5 5:4 1:8 8:1 9:16 16:9 21:9".split(),
        )
        p.add_argument(
            "--background", choices=["auto", "opaque", "transparent"], default="auto"
        )
        p.add_argument("-n", type=int, choices=range(1, 11), default=1)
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
