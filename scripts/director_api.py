"""Text-only JSON director transports. No service discovery, credentials in files or redirects."""
import http.client
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

PRESETS = Path(__file__).resolve().parents[1] / "assets/providers"
NAMES = ("deepseek-flash", "local", "anthropic", "custom")
LIMIT = 4 * 1024 * 1024
PRIVATE = re.compile(r"(?:^|_)(?:video|audio|image|media|file|files|path|base64|binary|"
                     r"authorization|api_key|password|secret|access_token)(?:_|$)", re.I)
EMBEDDED = re.compile(r"data:[^,\s]{0,100};base64,|file://|(?:^|\s)(?:/Users/|/home/|[A-Za-z]:\\)"
                      r"|[A-Za-z0-9+/]{512,}={0,2}|^sk-[a-zA-Z0-9_-]{16,}$", re.I)


def _safe_text(value, depth=0):
    if depth > 32:
        raise ValueError("请求数据嵌套太深。")
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or PRIVATE.search(key) or EMBEDDED.search(key):
                raise ValueError("请求只能包含文字与剪辑数据，请移除媒体、路径及凭据。")
            _safe_text(item, depth+1)
    elif isinstance(value, list):
        if len(value) > 256 and all(type(v) in (int, float) for v in value):
            raise ValueError("请勿提交媒体采样数据。")
        for item in value:
            _safe_text(item, depth+1)
    elif isinstance(value, str):
        if EMBEDDED.search(value):
            raise ValueError("请求含疑似媒体、私有路径或凭据。")
    elif value is not None and type(value) not in (int, float, bool):
        raise ValueError("请求中包含非 JSON 数据。")


def _serialized(value):
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (ValueError, TypeError, RecursionError):
        raise ValueError("请使用有限数值与有效 UTF-8 JSON。") from None


def _json(text):
    def unique(items):
        obj = dict(items)
        if len(obj) != len(items):
            raise ValueError
        return obj
    try:
        result = json.loads(text, object_pairs_hook=unique)
        _serialized(result)  # also reject NaN, Infinity and unpaired surrogates
        return result
    except (ValueError, RecursionError, TypeError):
        raise ValueError("JSON 无效、字段重复或数值超出范围。") from None


def _validate(config):
    if not isinstance(config, dict):
        raise ValueError("模型配置须为 JSON 对象。")
    cfg = {"timeout": 60, "retries": 1, "max_tokens": 4096, "key_env": "", **config}
    protocol = cfg.get("protocol")
    if protocol not in ("chat", "anthropic", "custom"):
        raise ValueError("protocol 仅支持 chat、anthropic、custom。")
    if "base_url" in cfg:
        base=cfg.pop("base_url")
        if "url" in cfg or not isinstance(base,str):
            raise ValueError("请指定 url 或 base_url 中的一种")
        cfg["url"]=base.rstrip("/")+{"chat":"/chat/completions","anthropic":"/messages","custom":""}[protocol]
    fields = {"url", "model", "key_env", "protocol", "timeout", "retries", "max_tokens",
              "auth_header", "auth_prefix"}
    fields.update({"request", "response_path"} if protocol == "custom" else {"params"})
    if protocol == "anthropic":
        fields.add("version")
    if set(cfg) - fields:
        raise ValueError("模型配置存在未知字段。密钥只能通过 key_env 指定变量名。")
    def check(name, pattern, default=""):
        value = cfg.get(name, default)
        if not isinstance(value, str) or not re.fullmatch(pattern, value):
            raise ValueError(f"配置字段 {name} 无效。")
    check("url", r"https?://[!-~]{1,2048}")
    check("model", r"[a-zA-Z0-9_./:@+\-]{1,200}")
    check("key_env", r"(?:[A-Za-z_][A-Za-z0-9_]{0,127})?")
    check("auth_header", r"[A-Za-z][A-Za-z0-9-]{0,63}", "Authorization")
    check("auth_prefix", r"[A-Za-z0-9._ -]{0,32}")
    check("version", r"\d{4}-\d{2}-\d{2}", "2023-06-01")
    if cfg.get("auth_header", "").lower() in ("host", "content-length", "transfer-encoding",
                                              "connection", "content-type", "proxy-authorization"):
        raise ValueError("不支持此鉴权头。")
    try:
        url = urlsplit(cfg["url"])
        local = url.hostname in ("127.0.0.1", "localhost", "::1")
        if (not url.hostname or url.port == 0 or url.username is not None or
                any(c in cfg["url"] for c in "?#\\") or (not local and url.scheme != "https")):
            raise ValueError
    except ValueError:
        raise ValueError("需要 HTTPS 服务地址或本机回环地址，不得包含凭据、查询串或片段。") from None
    official = {"DEEPSEEK_API_KEY":"api.deepseek.com", "ANTHROPIC_API_KEY":"api.anthropic.com"}
    if cfg["key_env"] in official and (url.hostname != official[cfg["key_env"]] or url.port not in (None,443)):
        raise ValueError("官方密钥仅发往对应官方地址。自定义服务请使用专用变量名。")
    for field, lo, hi in (("timeout", .05, 600), ("retries", 0, 3), ("max_tokens", 1, 393216)):
        value = cfg[field]
        if not ((type(value) is int or field == "timeout" and type(value) is float) and lo <= value <= hi):
            raise ValueError(f"配置字段 {field} 超出范围。")
    if protocol == "custom":
        path = cfg.get("response_path")
        if not isinstance(cfg.get("request"), dict) or not isinstance(path, list) or any(
                not (isinstance(k, str) and k or type(k) is int and k >= 0) for k in path):
            raise ValueError("custom 需提供 request 对象和 response_path 数组。")
        _safe_text(cfg["request"])
        if not re.search(rb'"\$(?:payload|user)"', _serialized(cfg["request"])):
            raise ValueError("自定义请求需含 $payload 或 $user。")
    else:
        params = cfg.get("params", {})
        if not isinstance(params, dict) or set(params) - {
                "thinking", "response_format", "temperature", "top_p", "reasoning_effort", "seed"}:
            raise ValueError("不支持的模型参数。")
        _safe_text(params)
    if len(_serialized(cfg)) > 65536:
        raise ValueError("模型配置过大。")
    return cfg


def load_config(spec: str) -> dict:
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError("请明确指定模型预设名或 JSON 文件路径。")
    if spec == "deepseek":
        spec = "deepseek-flash"
    try:
        path = PRESETS / (spec+".json") if spec in NAMES else Path(spec).expanduser()
        if not path.is_file() or path.stat().st_size > 65536:
            raise ValueError
        obj = _json(path.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError, RuntimeError):
        raise ValueError("找不到模型配置，或文件不是有效的 UTF-8 JSON（上限 64 KiB）。") from None
    return _validate(obj)


def doctor(config: dict) -> dict:
    cfg = _validate(config)
    info = {k: cfg[k] for k in ("protocol","model","url","key_env","timeout","retries","max_tokens")}
    info["local"] = urlsplit(cfg["url"]).hostname in ("127.0.0.1", "localhost", "::1")
    info["requires_key"] = bool(cfg["key_env"])
    return info


def _body(cfg, system, data):
    if not isinstance(system, str) or not system.strip() or not isinstance(data, dict):
        raise ValueError("需要非空系统指令和文本数据对象。")
    _safe_text(system)
    _safe_text(data)
    instruction = system + "\nReturn only one valid JSON object. No Markdown or commentary."
    user = _serialized(data).decode()
    values = {"$model": cfg["model"], "$system": instruction, "$user": user,
              "$payload": data, "$max_tokens": cfg["max_tokens"]}
    def expand(obj):
        if isinstance(obj, dict):
            return {k: expand(v) for k,v in obj.items()}
        if isinstance(obj, list):
            return [expand(v) for v in obj]
        return values.get(obj, obj) if isinstance(obj, str) else obj
    if cfg["protocol"] == "custom":
        body = expand(cfg["request"])
    else:
        body = dict(model=cfg["model"], max_tokens=cfg["max_tokens"], stream=False,
                    messages=[{"role":"user", "content":user}], **cfg.get("params",{}))
        if cfg["protocol"] == "chat":
            body["messages"].insert(0, {"role":"system", "content":instruction})
        else:
            body["system"] = instruction
    raw = _serialized(body)
    if len(raw) > LIMIT:
        raise ValueError("文字请求过大，请缩小转写分段。")
    return raw


def _extract(cfg, raw):
    try:
        item = _json(raw.decode("utf-8-sig"))
        if cfg["protocol"] == "chat":
            choice = item["choices"][0]
            if choice.get("finish_reason") not in (None, "stop"):
                raise ValueError
            item = choice["message"]["content"]
        elif cfg["protocol"] == "anthropic":
            if item.get("stop_reason") not in (None, "end_turn", "stop_sequence"):
                raise ValueError
            item = "".join(b["text"] for b in item["content"] if b["type"] == "text")
        else:
            for key in cfg["response_path"]:
                item = item[key]
        if isinstance(item, str):
            fence = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", item, re.I | re.S)
            item = _json(fence[1] if fence else item)
        if not isinstance(item, dict):
            raise ValueError
        return item
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        raise ValueError("模型响应缺少有效的完整 JSON 对象。") from None


def generate(config: dict, system: str, payload: dict) -> dict:
    cfg = _validate(config)
    raw = _body(cfg, system, payload)
    target = urlsplit(cfg["url"])
    headers = {"Content-Type":"application/json", "Accept":"application/json"}
    anthropic = cfg["protocol"] == "anthropic"
    if anthropic:
        headers["anthropic-version"] = cfg.get("version", "2023-06-01")
    if cfg["key_env"]:
        key = os.environ.get(cfg["key_env"], "")
        if not re.fullmatch(r"[!-~]{1,4096}", key):
            raise ValueError(f"请在当前运行环境设置有效的 {cfg['key_env']}。")
        header = cfg.get("auth_header", "x-api-key" if anthropic else "Authorization")
        headers[header] = cfg.get("auth_prefix", "" if anthropic else "Bearer ") + key
    cls = http.client.HTTPSConnection if target.scheme == "https" else http.client.HTTPConnection
    for attempt in range(cfg["retries"]+1):
        conn = cls(target.hostname, target.port, timeout=cfg["timeout"])
        delay = .3 * 2**attempt
        try:
            conn.request("POST", target.path or "/", raw, headers)
            resp = conn.getresponse()
            if resp.status == 200:
                answer = resp.read(LIMIT+1)
                if len(answer) > LIMIT:
                    raise ValueError("模型响应超过 4 MiB。")
                try:
                    return _extract(cfg, answer)
                except ValueError as error:
                    message = str(error)
            else:
                message = f"模型服务返回 HTTP {resp.status}。"
                if resp.status not in (408, 429, 500, 502, 503, 504, 529):
                    raise ValueError(message)
                after = resp.getheader("Retry-After", "")
                if re.fullmatch(r"[0-9]+", after):
                    if len(after) > 2 or int(after) > 30:
                        raise ValueError(message+"请稍后再试。")
                    delay = max(delay, int(after))
        except (OSError, http.client.HTTPException):
            message = "连接模型服务失败或请求超时。"
        finally:
            conn.close()
        if attempt == cfg["retries"]:
            raise ValueError(message)
        time.sleep(delay)


def normalize(config):
    return _validate(config)
