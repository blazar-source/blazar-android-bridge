import base64,hashlib,tempfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import ec
from starlette.testclient import TestClient
from agent_pairing import Store,message,digest,opaque
from agent_transport import create_app
def b64(b):return base64.urlsafe_b64encode(b).decode().rstrip("=")
def main():
    with tempfile.TemporaryDirectory() as t:
        store=Store(Path(t)/"fixture.sqlite3")
        key=ec.generate_private_key(ec.SECP256R1())
        wrong=ec.generate_private_key(ec.SECP256R1())
        raw=key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
        code=store.issue("poco-pad")
        def sign(k,m):return b64(k.sign(m,ec.ECDSA(hashes.SHA256())))
        msg=message("pair",digest(code),hashlib.sha256(raw).hexdigest())
        payload={"code":code,"pub":b64(raw),"sig":sign(key,msg)}
        with TestClient(create_app(store)) as c:
            def post(path,d):return c.post("/agent/v1/"+path,json=d)
            assert post("pair",{**payload,"sig":sign(wrong,msg)}).status_code==403
            assert post("pair",{**payload,"code":opaque()}).status_code==403
            with ThreadPoolExecutor(2) as ex:
                rs=list(ex.map(lambda _:post("pair",payload),range(2)))
            assert sorted(r.status_code for r in rs)==[200,403]
            result=next(r.json() for r in rs if r.status_code==200)
            id=result["device_id"];assert result["alias"]=="poco-pad"
            recovery={**payload,"sig":sign(key,message("recover",digest(code),hashlib.sha256(raw).hexdigest()))}
            assert post("recover",recovery).json()==result
            assert post("recover",payload).status_code==403
            assert post("recover",{**recovery,"sig":sign(wrong,message("recover",digest(code),hashlib.sha256(raw).hexdigest()))}).status_code==403
            print("PASS one-time pairing, key possession, concurrent redemption and explicit recovery")
            nonce=post("challenge",{"device_id":id}).json()["nonce"]
            assert post("challenge",{"device_id":id}).json()["nonce"]==nonce
            data={"device_id":id,"nonce":nonce,"sig":sign(key,message("heartbeat",id,nonce))}
            assert post("heartbeat",{**data,"sig":sign(wrong,message("heartbeat",id,nonce))}).status_code==403
            with ThreadPoolExecutor(2) as ex:
                rs=list(ex.map(lambda _:post("heartbeat",data),range(2)))
            assert sorted(r.status_code for r in rs)==[200,403]
            print("PASS signed heartbeat and concurrent replay denial")
            nonce=post("challenge",{"device_id":id}).json()["nonce"]
            with store.tx() as db:db.execute("UPDATE challenges SET expires=0")
            assert post("heartbeat",{"device_id":id,"nonce":nonce,"sig":sign(key,message("heartbeat",id,nonce))}).status_code==403
            assert store.revoke("poco-pad")
            assert post("recover",recovery).status_code==403
            assert post("challenge",{"device_id":id}).status_code==403
            assert post("heartbeat",data).status_code==403
            assert post("shell",{}).status_code==400
            assert c.post("/agent/v1/pair",content=b"x"*4097,headers={"Content-Type":"application/json"}).status_code==413
            print("PASS expiry, revocation, bounded request and no shell")
            with store.db() as db:
                assert db.execute("SELECT count(*) FROM pairs WHERE digest=?",(digest(code),)).fetchone()[0]==0
        print("P7B_PAIRING_PROTOCOL_PASS")
if __name__=="__main__":main()
