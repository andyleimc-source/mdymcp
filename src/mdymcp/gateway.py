"""HAP gateway client — 透明代理 api2.mingdao.com/mcp 的 JSON-RPC 工具。

启动时对远端 `/mcp` 发 `initialize` + `tools/list` 拿到工具 schema；
之后把 `call_tool` 直接透传到远端，支持 application/json 和 text/event-stream
两种响应格式。Token 使用 `auth.ensure_hap_token()`，即用户在 .env 配置的 HAP PAT（pat_xxx）；
PAT 失效时直接报错指向重新生成，不做无意义的刷新重试（静态 PAT 重取还是同一个值）。
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .auth import ensure_hap_token

GATEWAY_URL = "https://api2.mingdao.com/mcp"
PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "mdymcp", "version": "0.2.0"}

log = logging.getLogger("mdymcp.gateway")


class GatewayError(RuntimeError):
    pass


class HapGateway:
    def __init__(self) -> None:
        self._tools: list[dict[str, Any]] = []
        self._id = 0

    def _next_id(self) -> int:
        self._id += 1
        return self._id

    def _build_url(self, token: str) -> str:
        return f"{GATEWAY_URL}?Authorization=Bearer%20{urllib.parse.quote(token, safe='')}"

    def _post(self, token: str, body: dict[str, Any]) -> dict[str, Any]:
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            self._build_url(token),
            data=data,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "User-Agent": "mdymcp/0.2",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            ctype = resp.headers.get("Content-Type", "").lower()
            raw = resp.read().decode("utf-8", errors="replace")
        if "text/event-stream" in ctype:
            return self._parse_sse(raw)
        return json.loads(raw)

    @staticmethod
    def _parse_sse(raw: str) -> dict[str, Any]:
        # 取最后一条 data 行的 JSON（MCP SSE 一般一条 data 就是完整的 JSON-RPC 响应）
        last: str | None = None
        for line in raw.splitlines():
            if line.startswith("data: "):
                last = line[6:]
            elif line.startswith("data:"):
                last = line[5:].lstrip()
        if last is None:
            raise GatewayError(f"SSE response has no data line: {raw[:200]!r}")
        return json.loads(last)

    def _rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        body = {"jsonrpc": "2.0", "method": method, "id": self._next_id()}
        if params is not None:
            body["params"] = params

        try:
            token = ensure_hap_token()
            resp = self._post(token, body)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise GatewayError(
                    "[HAP] PAT 无效或已过期（401）。请去 "
                    "https://www.mingdao.com/personal?type=pat 重新生成，"
                    "并更新 .env 的 MD_HAP_PAT（或重跑 mdymcp-install）。"
                ) from e
            raise GatewayError(f"HAP gateway HTTP {e.code}: {e.reason}") from e

        if "error" in resp:
            err = resp["error"]
            raise GatewayError(f"HAP gateway error: {err.get('message', err)}")
        return resp.get("result", {})

    def initialize(self) -> None:
        self._rpc(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": CLIENT_INFO,
            },
        )

    def list_tools(self) -> list[dict[str, Any]]:
        if self._tools:
            return self._tools
        try:
            self.initialize()
            result = self._rpc("tools/list")
        except Exception as e:
            log.warning("HAP gateway 初始化或拉取工具失败（跳过远端注册）：%s", e)
            return []
        self._tools = result.get("tools", [])
        return self._tools

    _TOKEN_INVALID_ERROR_CODES = frozenset({"600100", "600101"})
    _TOKEN_INVALID_PHRASES = ("token无效", "token过期", "token is invalid", "invalid_token")

    def call_tool(self, name: str, arguments: dict[str, Any] | None) -> dict[str, Any]:
        params = {"name": name, "arguments": arguments or {}}
        result = self._rpc("tools/call", params)
        if self._looks_like_token_invalid(result):
            raise GatewayError(
                "[HAP] PAT 已失效。请去 https://www.mingdao.com/personal?type=pat "
                "重新生成，并更新 .env 的 MD_HAP_PAT（或重跑 mdymcp-install）。"
            )
        return result

    @classmethod
    def _looks_like_token_invalid(cls, result: dict[str, Any]) -> bool:
        """HAP 在 JSON-RPC 成功响应里用 content 文本里的结构化错误字段表达 token 失效。"""
        content = result.get("content")
        if not isinstance(content, list):
            return False
        is_error = bool(result.get("isError"))
        for item in content:
            if not isinstance(item, dict):
                continue
            text = item.get("text")
            if not isinstance(text, str):
                continue
            stripped = text.strip()
            if not stripped:
                continue
            try:
                payload = json.loads(stripped)
            except (ValueError, TypeError):
                payload = None

            if isinstance(payload, dict):
                if payload.get("success") is True:
                    continue
                for key in ("error_code", "errorCode", "code"):
                    val = payload.get(key)
                    if val is not None and str(val) in cls._TOKEN_INVALID_ERROR_CODES:
                        return True
                for key in ("error_msg", "errorMsg", "error_description", "error", "message", "msg"):
                    val = payload.get(key)
                    if isinstance(val, str):
                        lowered = val.lower()
                        if any(phrase in lowered for phrase in cls._TOKEN_INVALID_PHRASES) or any(
                            code in val for code in cls._TOKEN_INVALID_ERROR_CODES
                        ):
                            return True
                if payload.get("token") == "" and not payload.get("data"):
                    return True
                continue

            if is_error or len(stripped) <= 300:
                lowered = stripped.lower()
                if any(phrase in lowered for phrase in cls._TOKEN_INVALID_PHRASES):
                    return True
                if is_error and any(code in stripped for code in cls._TOKEN_INVALID_ERROR_CODES):
                    return True
        return False
