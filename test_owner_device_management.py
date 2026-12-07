"""Opt-in owner device management, isolated HTTP/MCP + real fixture keys."""
import hashlib,json,re,secrets,tempfile,time
from pathlib import Path
from starlette.testclient import TestClient
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from mcp.server.auth.provider import AccessToken
import android_oauth_authority as authority
from android_owner_gateway import OwnerPolicy,create_app
from native_registry import NativeRegistry
from owner_enrollment import PATH,COOKIE
from owner_device_access import ManagedAccess
from agent_pairing import digest
from test_command_ipc import fixture
from test_native_commands import sign,b64

def main():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        queue,_,_,client=fixture(root)
        allow=root/"allowed.json"
        original=json.dumps({"devices":["poco-pad","poco-phone"]})
        allow.write_text(original)
        password=secrets.token_urlsafe(32)
        provider=authority.OwnerOAuthProvider(authority.OAuthStore(root/"oauth.db"),
                                              authority.owner_password_hash(password))
        backend=NativeRegistry(queue.registry.path)
        backend.command_client=client
        backend.control_tools=True
        policy=OwnerPolicy(allow,native=True)
        app=create_app(provider,policy,18769,backend=backend,enable_device_management=True)
        token=secrets.token_urlsafe(32)
        info=AccessToken(token=token,client_id="fixture-client",scopes=[authority.SCOPE],
                         expires_at=int(time.time())+900,resource=authority.PUBLIC_MCP,subject="owner")
        payload=info.model_dump(mode="json");payload.pop("token",None)
        payload["grant_id"]=secrets.token_urlsafe(32)
        provider.store.put("access",token,"fixture-client",payload,time.time()+900)
        def pair(code):
            key=ec.generate_private_key(ec.SECP256R1())
            pub=key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
            return queue.registry.pair(code,b64(pub),sign(key,"pair",digest(code),hashlib.sha256(pub).hexdigest()))
        alias="fixture-new-tablet"
        pair(queue.registry.issue("fixture-unapproved-key"))
        with TestClient(app,base_url="https://127.0.0.1:18769",follow_redirects=False) as c:
            def form(action,alias=""):
                r=c.get(PATH,params={"action":action})
                assert r.status_code==200
                assert "fixture-new-tablet" not in r.text and "fixture-unapproved-key" not in r.text
                assert "no-store" in r.headers["cache-control"]
                assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
                t=re.search(r'name="ticket" value="([^"]+)"',r.text).group(1)
                return dict(ticket=t,alias=alias,password=password,action=action)
            def post(f,origin=authority.ISSUER):
                return c.post(PATH,data=f,headers={"Origin":origin})
            def rpc(name,args):
                r=c.post("/mcp",headers={"Authorization":"Bearer "+token,
                    "Accept":"application/json, text/event-stream","MCP-Protocol-Version":"2025-11-25"},
                    json={"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":name,"arguments":args}})
                assert r.status_code==200,r.status_code
                return r.json()["result"]
            def result(r):
                assert not r.get("isError"),r
                return r.get("structuredContent") or json.loads(r["content"][0]["text"])
            assert post(form("list"),"https://other.invalid").status_code==403
            f=form("new",alias);f["password"]="wrong"
            assert post(f).status_code==401
            assert alias not in policy.devices("owner")
            assert post(form("new","windows")).status_code==409
            assert post(form("new","fixture-unapproved-key")).status_code==409
            assert "fixture-unapproved-key" not in policy.devices("owner")
            assert post(form("pair",alias)).status_code==403
            f=form("new",alias)
            r=post(f);assert r.status_code==200,r.status_code
            assert r.headers["referrer-policy"]=="no-referrer"
            code=re.search(r'<textarea[^>]+>([A-Za-z0-9_-]{43})</textarea>',r.text).group(1)
            assert pair(code)["alias"]==alias
            assert allow.read_text()==original
            assert alias in policy.devices("owner") and policy.devices("other")==[]
            assert result(rpc("android_devices",{}))[alias] in ("heartbeat_stale","recent_heartbeat")
            assert result(rpc("android_status",{"device":alias}))["device"]==alias
            c.cookies.set(COOKIE,f["ticket"],domain="127.0.0.1",path=PATH)
            assert post(f).status_code==409
            assert post(form("new",alias)).status_code==409
            assert post(form("pair",alias)).status_code==409
            r=post(form("list"));assert r.status_code==200 and alias in r.text and "fixture-unapproved-key" not in r.text
            assert code not in r.text
            assert post(form("pause",alias)).status_code==200
            assert alias not in policy.devices("owner")
            assert rpc("android_live_diagnostics",{"device":alias}).get("isError") is True
            assert alias not in result(rpc("android_devices",{}))
            with queue.registry.db() as db:
                assert db.execute("SELECT revoked FROM devices WHERE alias=?",(alias,)).fetchone()[0]==0
                assert db.execute("SELECT COUNT(*) FROM native_commands").fetchone()[0]==0
            assert post(form("resume",alias)).status_code==200
            assert result(rpc("android_status",{"device":alias}))["device"]==alias
            assert post(form("pause","poco-pad")).status_code==200
            assert "poco-pad" not in policy.devices("owner")
            assert post(form("resume","poco-pad")).status_code==200
            # A static alias removed by the administrator must not be resurrected
            # by its pause/resume row.
            allow.write_text(json.dumps({"devices":["poco-phone"]}))
            assert "poco-pad" not in policy.devices("owner")
            assert post(form("resume","poco-pad")).status_code==403
            allow.write_text(original)
            assert post(form("pause","does-not-exist")).status_code==403
            # Unknown code issuance never grants access or exposes the lost code.
            issue=client.issue_pairing
            def lost(name):
                issue(name)
                raise OSError("fixture lost response")
            client.issue_pairing=lost
            try:
                r=post(form("new","fixture-lost"))
                assert r.status_code==503 and "<textarea" not in r.text
                assert "fixture-lost" not in policy.devices("owner")
            finally:client.issue_pairing=issue
            assert post(form("pause",alias)).status_code==200
            assert queue.registry.revoke(alias)
        # Reconstruct the opt-in policy from the same existing owner database.
        persisted=OwnerPolicy(allow,native=True)
        persisted.managed=ManagedAccess(provider.store)
        assert alias in persisted.managed.known(persisted.configured("owner"))
        assert alias not in persisted.devices("owner")
        with TestClient(create_app(provider,persisted,18769,backend=backend,enable_device_management=True),
                        base_url="https://127.0.0.1:18769") as c:
            r=c.get(PATH,params={"action":"resume"})
            t=re.search(r'name="ticket" value="([^"]+)"',r.text).group(1)
            assert c.post(PATH,data=dict(ticket=t,alias=alias,password=password,action="resume"),
                          headers={"Origin":authority.ISSUER}).status_code==200
            assert backend.status(alias)["connection"]=="revoked"
        # Opt-out reverts to original configured aliases. No permission change
        # on production, no real device or credentials touched.
        legacy=OwnerPolicy(allow,native=True)
        assert legacy.devices("owner")==["poco-pad","poco-phone"]
        with TestClient(create_app(provider,legacy,18769,backend=backend),
                        base_url="https://127.0.0.1:18769") as c:
            r=c.get(PATH)
            assert 'name="action"' not in r.text
            t=re.search(r'name="ticket" value="([^"]+)"',r.text).group(1)
            assert c.post(PATH,data=dict(ticket=t,alias=alias,password=password,action="resume"),
                          headers={"Origin":authority.ISSUER}).status_code==400
        print("MANAGED_OWNER_AUTH_CSRF_SCOPE_PAIR_NO_ADOPTION_PASS")
        print("MANAGED_OWNER_PAUSE_RESUME_PERSISTENCE_STATIC_POLICY_PASS")
        print("MANAGED_OWNER_UNKNOWN_CODE_FAIL_CLOSED_AND_OPT_OUT_PASS")

if __name__=="__main__":main()
