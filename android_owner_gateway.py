"""Independent owner OAuth + MCP diagnostics gateway (development, loopback only).

Uses the adapted BLAZAR owner authority and its own database/password verifier.
The original production authority, tokens and password verifier are never read.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import re
import time
from pathlib import Path
from mcp.server.auth.provider import AccessToken
from starlette.responses import JSONResponse
import uvicorn
import android_oauth_authority as authority
import oauth_gateway as resource_gateway
from owner_enrollment import PATH as ENROLL_PATH,create_enrollment_app

ROOT=Path(__file__).resolve().parent
AUTH_PATHS=frozenset(("/.well-known/oauth-authorization-server","/authorize","/token","/register","/revoke","/owner/approve"))
RESOURCE_PATHS=frozenset(("/mcp","/.well-known/oauth-protected-resource","/.well-known/oauth-protected-resource/mcp"))

class OwnerPolicy:
    issuer=authority.ISSUER
    def __init__(self,path,native=False):
        self.path=Path(path)
        if not native:raise ValueError("This edition supports Android Native only")
        self.native=True
        self.managed=None
        self.configured("owner")
    def configured(self,subject):
        if subject!="owner": return []
        raw=json.loads(self.path.read_text(encoding="utf-8-sig"))
        devices=raw["devices"]
        allowed=lambda d: isinstance(d,str) and re.fullmatch(r"[a-z][a-z0-9-]{0,39}",d) is not None
        if not isinstance(devices,list) or any(not allowed(d) for d in devices):
            raise ValueError("Invalid device allowlist")
        return list(dict.fromkeys(devices))

    def devices(self,subject):
        configured=self.configured(subject)
        if subject!="owner" or not self.native or self.managed is None:
            return configured
        return self.managed.effective(configured)

class OpaqueVerifier:
    def __init__(self,provider,policy):
        self.provider=provider
        self.policy=policy
    def _verify_scope(self,token,required_scope):
        if required_scope not in self.provider.enabled_scopes:
            raise PermissionError("Scope is not enabled")
        if not 32<=len(token)<=512 or not re.fullmatch(r"[A-Za-z0-9_-]+",token):
            raise PermissionError("Invalid bearer")
        record=self.provider.store.get("access",token)
        if not record: raise PermissionError("Unknown, expired or revoked access token")
        info=AccessToken.model_validate({**record[1],"token":token})
        if (info.client_id!=record[0] or info.subject!="owner"
            or info.resource!=self.provider.resource or info.scopes!=[required_scope]
            or info.expires_at is None or info.expires_at<=time.time()
            or not self.policy.devices(info.subject)):
            raise PermissionError("Token outside Android owner scope")
        return info,record[1]

    def verify(self,token):
        # The existing Android MCP endpoint continues to accept only its
        # original owner scope, even when transfer enrollment is enabled.
        info,_=self._verify_scope(token,authority.SCOPE)
        return info.subject


def create_app(provider,policy,port=18767,backend=None,*,enable_device_management=False):
    if port not in (18765,18767,18769): raise ValueError('Invalid dedicated gateway port')
    allowed_hosts={f'127.0.0.1:{port}'.encode(),f'localhost:{port}'.encode()}
    if provider.issuer!=authority.ISSUER or provider.resource!=authority.PUBLIC_MCP:
        raise ValueError("Independent Android issuer/resource required")
    auth_app=authority.create_app(provider)
    enrollment_app=None
    if enable_device_management:
        if not policy.native or backend is None or getattr(backend,"command_client",None) is None:
            raise ValueError("Managed devices require the native owner gateway")
        from owner_device_access import ManagedAccess
        policy.managed=ManagedAccess(provider.store)
    if policy.native and backend is not None and getattr(backend,"command_client",None) is not None:
        enrollment_app=create_enrollment_app(provider,policy,backend.command_client,
                                             backend=backend,managed=policy.managed)
    verifier=OpaqueVerifier(provider,policy)
    mcp_app=resource_gateway.create_app(policy,verifier,backend=backend)
    async def app(scope,receive,send):
        if scope["type"]=="lifespan":
            return await mcp_app(scope,receive,send)
        if scope["type"]!="http": return
        hosts=[v for k,v in scope["headers"] if k.lower()==b"host"]
        if len(hosts)!=1 or hosts[0].lower() not in allowed_hosts:
            return await JSONResponse({"error":"invalid host"},status_code=400)(scope,receive,send)
        path=scope["path"]
        if path in RESOURCE_PATHS:
            return await mcp_app(scope,receive,send)
        if path not in AUTH_PATHS and not (path==ENROLL_PATH and enrollment_app is not None):
            return await JSONResponse({"error":"not found"},status_code=404)(scope,receive,send)
        # Bound OAuth form/JSON bodies independently of the MCP request limit.
        if scope["method"]=="POST":
            body=bytearray()
            while True:
                message=await receive()
                if message["type"]=="http.disconnect": return
                body.extend(message.get("body",b""))
                if len(body)>65536:
                    return await JSONResponse({"error":"request too large"},status_code=413)(scope,receive,send)
                if not message.get("more_body",False): break
            original_receive=receive
            sent=False
            async def receive():
                nonlocal sent
                if not sent:
                    sent=True
                    return {"type":"http.request","body":bytes(body),"more_body":False}
                return await original_receive()
        async def secured_send(message):
            if message["type"]=="http.response.start":
                h=[(k,v) for k,v in message.get("headers",[]) if k.lower() not in (b"cache-control",b"referrer-policy",b"x-content-type-options")]
                # Chromium sends Origin: null on form POST from a no-referrer document.
                # Keep strict Origin validation; never send referrers cross-origin.
                referrer=b"same-origin" if path in ("/owner/approve",ENROLL_PATH) and scope["method"]=="GET" else b"no-referrer"
                h.extend([(b"cache-control",b"no-store"),(b"referrer-policy",referrer),(b"x-content-type-options",b"nosniff")])
                message={**message,"headers":h}
            await send(message)
        selected=enrollment_app if path==ENROLL_PATH else auth_app
        return await selected(scope,receive,secured_send)
    return app

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--db",type=Path,required=True)
    p.add_argument("--password-file",type=Path,required=True)
    p.add_argument("--devices-file",type=Path,required=True)
    p.add_argument("--port",type=int,choices=[18765,18767,18769],default=18767)
    source=p.add_mutually_exclusive_group()
    source.add_argument("--native-db",type=Path)
    source.add_argument("--native-snapshot",type=Path)
    p.add_argument("--command-socket",type=Path)
    p.add_argument("--control-tools",action="store_true")
    p.add_argument("--manage-devices",action="store_true",help="Enable explicit owner-managed native aliases")
    args=p.parse_args()
    if args.password_file.is_symlink() or not args.password_file.is_file():
        p.error("Private Android owner password verifier required")
    if os.name!="nt" and args.password_file.stat().st_mode & 0o077:
        p.error("Password verifier must be owner-only")
    encoded=args.password_file.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"scrypt-v1:[0-9a-f]{64}:[0-9a-f]{64}",encoded):
        p.error("Invalid verifier")
    backend=None
    if args.native_db or args.native_snapshot:
        from native_registry import NativeRegistry
        backend=NativeRegistry(args.native_db or args.native_snapshot,snapshot=args.native_snapshot is not None)
        backend._read()
        if args.command_socket:
            from command_ipc import CommandClient
            backend.command_client=CommandClient(args.command_socket)
    elif args.command_socket:
        p.error('Command socket requires native backend')
    if backend is None or not args.command_socket:p.error("Native backend and command socket required")
    if backend is not None:backend.control_tools=args.control_tools
    policy=OwnerPolicy(args.devices_file,native=backend is not None)
    provider=authority.OwnerOAuthProvider(authority.OAuthStore(args.db),encoded)
    uvicorn.run(create_app(provider,policy,args.port,backend=backend,
        enable_device_management=args.manage_devices),host="127.0.0.1",port=args.port,
        access_log=False,log_level="warning",proxy_headers=False,server_header=False,limit_concurrency=16,ws="none")
if __name__=="__main__":main()
