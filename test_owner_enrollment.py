"""Enrollment browser flow: synthetic owner and isolated SQLite, no production secrets."""
import hashlib,json,re,secrets,tempfile,time
from pathlib import Path
from starlette.testclient import TestClient
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
import android_oauth_authority as authority
from android_owner_gateway import OwnerPolicy,create_app
from native_registry import NativeRegistry
from owner_enrollment import PATH,COOKIE,Enrollment,MAX_ATTEMPTS
from agent_pairing import digest
from test_command_ipc import fixture
from test_native_commands import sign,b64

def main():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        store,key,dev,client=fixture(root)
        allow=root/"allowed.json"
        allow.write_text(json.dumps({"devices":["poco-pad","poco-phone"]}))
        policy=OwnerPolicy(allow,native=True)
        password=secrets.token_urlsafe(32)
        provider=authority.OwnerOAuthProvider(authority.OAuthStore(root/"oauth.db"),authority.owner_password_hash(password))
        backend=NativeRegistry(store.registry.path)
        backend.command_client=client
        backend.control_tools=True
        app=create_app(provider,policy,18769,backend=backend)
        # Production proxy uses a loopback Host, but HTTPS Origin remains public.
        with TestClient(app,base_url="https://127.0.0.1:18769",follow_redirects=False) as c:
            def form(alias="poco-phone"):
                r=c.get(PATH,params={"device":alias})
                assert r.status_code==200
                assert "no-store" in r.headers["cache-control"]
                assert r.headers["referrer-policy"]=="same-origin"
                assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
                cookie=r.headers["set-cookie"].lower()
                assert all(x in cookie for x in ("secure","httponly","samesite=strict","path=/owner/devices"))
                t=re.search(r'name="ticket" value="([^"]+)"',r.text).group(1)
                return {"ticket":t,"alias":alias,"password":password}
            def post(f,origin=authority.ISSUER):
                return c.post(PATH,data=f,headers={"Origin":origin})
            def pair_count():
                with store.registry.db() as db:return db.execute("SELECT COUNT(*) FROM pairs").fetchone()[0]
            assert pair_count()==0
            f=form()
            assert post(f,"https://other.invalid").status_code==403
            assert pair_count()==0
            assert post(form(),"null").status_code==403
            f=form()
            f["ticket"]=f["ticket"][:-1]+("0" if f["ticket"][-1]!="0" else "1")
            assert post(f).status_code==403
            f=form()
            c.cookies.clear()
            assert post(f).status_code==403
            assert pair_count()==0
            f=form();f["password"]="wrong"
            assert post(f).status_code==401
            assert pair_count()==0
            assert post(form("not-allowed")).status_code==403
            assert post(form("poco-pad")).status_code==409
            assert pair_count()==0
            f=form()
            r=post(f)
            assert r.status_code==200,r.status_code
            assert r.headers["referrer-policy"]=="no-referrer"
            code=re.search(r'<textarea[^>]+>([A-Za-z0-9_-]{43})</textarea>',r.text).group(1)
            assert pair_count()==1
            with store.registry.db() as db:
                row=db.execute("SELECT alias,digest,expires FROM pairs").fetchone()
                assert row["alias"]=="poco-phone" and row["digest"]==digest(code)
                assert 0<row["expires"]-int(time.time())<=300
                assert code not in str(tuple(row))
            # Replay the original form with its original cookie: not a second issuance.
            c.cookies.set(COOKIE,f["ticket"],domain="127.0.0.1",path=PATH)
            assert post(f).status_code==409
            assert pair_count()==1
            phone=ec.generate_private_key(ec.SECP256R1())
            pub=phone.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
            sig=sign(phone,"pair",digest(code),hashlib.sha256(pub).hexdigest())
            registered=store.registry.pair(code,b64(pub),sig)
            assert registered["alias"]=="poco-phone"
            assert registered["device_id"]!=dev
            assert post(form()).status_code==409
            assert pair_count()==0
            with store.registry.db() as db:
                assert {r[0] for r in db.execute("SELECT alias FROM devices")}=={"poco-pad","poco-phone"}
            # Global shared owner login throttle, not a bypass of existing auth limits.
            with provider.store.connection() as db:
                db.executemany("INSERT INTO owner_failures(attempted) VALUES (?)",[(time.time(),)]*20)
            assert post(form()).status_code==429
            print("OWNER_ENROLLMENT_AUTH_ORIGIN_CSRF_REPLAY_PAIR_ISOLATION_PASS")
        # No enrollment route in legacy gateway without authorized command IPC.
        with TestClient(create_app(provider,policy,18769,backend=NativeRegistry(store.registry.path)),base_url="https://127.0.0.1:18769") as c:
            assert c.get(PATH).status_code==404
        print("OWNER_ENROLLMENT_LEGACY_DISABLED_PASS")
if __name__=="__main__":main()
