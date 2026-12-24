"""HTTP 薄层限流辅助函数（零 SQL）。"""

from __future__ import annotations

from fastapi import Request


def extract_client_ip(request: Request, *, trust_proxy_headers: bool = False) -> str:
    """提取客户端 IP；默认仅信任直连地址，避免伪造 X-Forwarded-For 绕过限流。"""
    if trust_proxy_headers:
        forwarded_for = request.headers.get("X-Forwarded-For")
        if forwarded_for:
            first_hop = forwarded_for.split(",", 1)[0].strip()
            if first_hop:
                return first_hop
    if request.client is not None and request.client.host:
        return request.client.host.strip()
    return "unknown"
