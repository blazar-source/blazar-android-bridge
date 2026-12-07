"""Fresh empty standalone installation fixture; no production server or devices."""
import hashlib
import json
import re
import secrets
import socket
import tempfile
import threading
from pathlib import Path
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from starlette.testclient import TestClient
from agent_pairing import Store,digest
from agent_transport import create_app as pairing_app
from native_commands import CommandStore
from command_ipc import CommandClient,serve_connection
from native_registry import NativeRegistry
from publish_native_status import publish
from public_config import require_origin,validate_origin
from android_owner_gateway import OwnerPolicy,create_app
import android_oauth_authority as authority
from test_native_commands import sign,b64

def main():
    origin=require_origin()
    assert authority.ISSUER==origin
    assert validate_origin("https://android.example.test")=="https://android.example.test"
    for bad in ("","http://example.test","https://example.test/","https://user@example.test",
                "https://example.test:443","https://127.0.0.1","https://a.example.test?x=1"):
        try:validate_origin(bad)
        except ValueError:pass
        else:raise AssertionError("Invalid origin accepted")
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        reg=Store(root/"devices.sqlite3")
        commands=CommandStore(reg)
        snapshot=root/"status.json"
        publish(reg.path,snapshot)
        allowed=root/"devices.json"
        allowed.write_text('{"devices":[]}',encoding="utf-8")
        def connect():
            a,b=socket.socketpair()
            threading.Thread(target=serve_connection,args=(b,commands),daemon=True).start()
            return a
        backend=NativeRegistry(snapshot,snapshot=True)
        backend.command_client=CommandClient(root/"unused.sock",connector=connect)
        backend.control_tools=True
        policy=OwnerPolicy(allowed,native=True)
        password=secrets.token_urlsafe(32)
        provider=authority.OwnerOAuthProvider(authority.OAuthStore(root/"oauth.db"),
                                              authority.owner_password_hash(password))
        app=create_app(provider,policy,18769,backend=backend,enable_device_management=True)
        with TestClient(app,base_url="https://127.0.0.1:18769") as c:
            assert policy.devices("owner")==[]
            assert c.get("/mcp").status_code==401
            form=c.get("/owner/devices",params={"action":"new"})
            assert form.status_code==200
            ticket=re.search(r'name="ticket" value="([^"]+)"',form.text).group(1)
            r=c.post("/owner/devices",data=dict(ticket=ticket,action="new",alias="fixture-first",password=password),
                     headers={"Origin":origin})
            assert r.status_code==200
            code=re.search(r'<textarea[^>]+>([A-Za-z0-9_-]{43})</textarea>',r.text).group(1)
            assert policy.devices("owner")==["fixture-first"]
            assert json.loads(allowed.read_text())=={"devices":[]}
            key=ec.generate_private_key(ec.SECP256R1())
            pub=key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
            with TestClient(pairing_app(reg)) as p:
                r=p.post("/agent/v1/pair",json={"code":code,"pub":b64(pub),
                    "sig":sign(key,"pair",digest(code),hashlib.sha256(pub).hexdigest())})
                assert r.status_code==200 and r.json()["alias"]=="fixture-first"
                dev=r.json()["device_id"]
                nonce=p.post("/agent/v1/challenge",json={"device_id":dev}).json()["nonce"]
                r=p.post("/agent/v1/heartbeat",json={"device_id":dev,"nonce":nonce,
                                                     "sig":sign(key,"heartbeat",dev,nonce)})
                assert r.status_code==200
            publish(reg.path,snapshot)
            assert backend.status("fixture-first")["connection"]=="recent_heartbeat"
            print("FRESH_EMPTY_REGISTRY_OWNER_PAIRING_PASS")
    print("STANDALONE_ORIGIN_VALIDATION_PASS")

if __name__=="__main__":main()
