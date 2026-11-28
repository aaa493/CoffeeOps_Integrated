import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def extract(messages, model, prompt):
    """Submit a structured leave-intake prompt to the configured provider."""
    base = os.getenv("COFFEEOPS_API_BASE") or "https://api.openai.com/v1"
    key = os.getenv("COFFEEOPS_API_KEY")
    headers = {"Content-Type": "application/json"}
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": prompt}] + [
            {"role": "user", "content": message} for message in messages
        ],
        "response_format": {"type": "json_object"},
    }
    if model == "qwen3.8-flash":
        payload["enable_thinking"] = False
    request = Request(base.rstrip("/") + "/chat/completions", json.dumps(payload).encode(), headers)
    if key:
        request.add_unredirected_header("Authorization", "Bearer " + key)
    try:
        with urlopen(request, timeout=35) as response:
            output = json.load(response)
        parsed = json.loads(output["choices"][0]["message"]["content"])
        if not isinstance(parsed, dict):
            raise ValueError()
        return parsed
    except HTTPError as error:
        hints = {400: "请核对模型名称和请求参数", 401: "请核对密钥和地域",
                 403: "请检查模型授权和账号状态", 404: "请核对模型名称和接口地址",
                 429: "已达到调用额度或频率限制"}
        hint = hints.get(error.code, "请稍后重试")
        if error.code == 403:
            try:
                body = json.load(error)
            except (ValueError, OSError):
                body = {}
            detail = body.get("error", body) if isinstance(body, dict) else {}
            code = str(detail.get("code", "")) if isinstance(detail, dict) else ""
            if code.lower() in ("accessdenied.unpurchased", "access_denied.unpurchased"):
                hint = f"请在百炼控制台检查服务开通状态和 {model} 的调用资格"
        raise RuntimeError(f"云端模型返回 HTTP {error.code}，{hint}。") from error
    except (URLError, TimeoutError) as error:
        raise RuntimeError("无法连接云端模型，请检查网络或稍后重试。") from error
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise RuntimeError("云端模型返回的数据格式无效，请重试。") from error
