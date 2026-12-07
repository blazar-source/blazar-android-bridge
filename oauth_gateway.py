"""P6c3c1: independent OAuth resource server, not deployed."""
from __future__ import annotations
import contextvars
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit
import anyio
import jwt
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.responses import JSONResponse
import uvicorn

ROOT=Path(__file__).resolve().parent
from public_config import require_origin
RESOURCE=require_origin()+"/mcp"
METADATA=require_origin()+"/.well-known/oauth-protected-resource/mcp"
SCOPE="android:diagnostics"
PORT=18767
AUTH=contextvars.ContextVar("android_oauth_subject",default=None)

def create_app(policy,verifier,backend=None):
    if backend is None:raise ValueError("Native backend required")
    mcp=FastMCP("BLAZAR Android OAuth Gateway",host="127.0.0.1",port=PORT,
        stateless_http=True,json_response=True,max_request_body_size=65536,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True,
            allowed_hosts=["127.0.0.1:*","localhost:*"],allowed_origins=[]))
    meta={"securitySchemes":[{"type":"oauth2","scopes":[SCOPE]}]}
    annotations=ToolAnnotations(readOnlyHint=True,destructiveHint=False,idempotentHint=True,openWorldHint=False)
    def permitted():
        sub=AUTH.get()
        if sub is None: raise PermissionError("Authentication required")
        devices=policy.devices(sub)
        if not devices: raise PermissionError("Owner revoked")
        return devices
    @mcp.tool(meta=meta,annotations=annotations)
    def android_devices()->dict:
        """List owner-authorized Android devices and their connection states."""
        devices=permitted()
        return backend.devices(devices)
    @mcp.tool(meta=meta,annotations=annotations)
    def android_status(device:str)->dict:
        """Read diagnostic status of an explicitly owner-authorized Android device."""
        if device not in permitted(): raise PermissionError("Device not authorized")
        return backend.status(device)
    if getattr(backend,"command_client",None) is not None:
        @mcp.tool(meta=meta,annotations=annotations)
        def android_live_diagnostics(device:str)->dict:
            """Request current battery, model, Android release and uptime from an authorized device."""
            if device not in permitted():raise PermissionError("Device not authorized")
            return backend.command_client.diagnostics(device)
    if getattr(backend,"control_tools",False):
        from control_tools import register_control_tools
        register_control_tools(mcp,backend,permitted,SCOPE)
    class OAuthMiddleware:
        def __init__(self,app):self.app=app
        async def __call__(self,scope,receive,send):
            if scope["type"]!="http":
                await self.app(scope,receive,send); return
            path=scope["path"]
            if path in ("/.well-known/oauth-protected-resource","/.well-known/oauth-protected-resource/mcp") and scope["method"]=="GET":
                await JSONResponse({"resource":RESOURCE,"authorization_servers":[policy.issuer],
                    "scopes_supported":[SCOPE],"bearer_methods_supported":["header"]})(scope,receive,send);return
            if path!="/mcp":
                await JSONResponse({"error":"not found"},status_code=404)(scope,receive,send);return
            auth=[v for k,v in scope["headers"] if k.lower()==b"authorization"]
            try:
                if len(auth)!=1 or not auth[0].startswith(b"Bearer "):raise PermissionError()
                subject=await anyio.to_thread.run_sync(verifier.verify,auth[0][7:].decode("ascii"))
            except Exception:
                await JSONResponse({"error":"unauthorized"},status_code=401,headers={
                    "WWW-Authenticate":'Bearer resource_metadata="'+METADATA+'", scope="'+SCOPE+'"',
                    "Cache-Control":"no-store"})(scope,receive,send);return
            ctx=AUTH.set(subject)
            try:await self.app(scope,receive,send)
            finally:AUTH.reset(ctx)
    return OAuthMiddleware(mcp.streamable_http_app())
