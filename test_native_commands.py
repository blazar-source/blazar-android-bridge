"""Offline protocol tests; generated fixture keys only."""
import base64,hashlib,json,tempfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import ec
from agent_pairing import Store,message,digest
from native_commands import CommandStore

def b64(b):return base64.urlsafe_b64encode(b).decode().rstrip("=")
def sign(k,*parts):return b64(k.sign(message(*parts),ec.ECDSA(hashes.SHA256())))
def deny(fn):
    try:fn()
    except (PermissionError,ValueError,RuntimeError):return
    raise AssertionError("Expected denial")
def main():
    with tempfile.TemporaryDirectory() as tmp:
        reg=Store(Path(tmp)/"fixture.sqlite3")
        def enroll(alias):
            key=ec.generate_private_key(ec.SECP256R1())
            pub=key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
            code=reg.issue(alias)
            dev=reg.pair(code,b64(pub),sign(key,"pair",digest(code),hashlib.sha256(pub).hexdigest()))["device_id"]
            return key,dev
        a,aid=enroll("fixture-pad"); b,bid=enroll("fixture-phone")
        clock=[10000]
        s=CommandStore(reg,lambda:clock[0])
        def claim(k,dev):
            nonce=s.challenge(dev)["nonce"]
            return s.claim(dev,nonce,sign(k,"command-claim",dev,nonce))
        def complete(k,dev,j,obj):
            raw=json.dumps(obj,ensure_ascii=False).encode()
            return s.complete(dev,j,b64(raw),sign(k,"command-result",dev,j,hashlib.sha256(raw).hexdigest()))
        obj={"battery_percent":72,"android_release":"16","model":"Fixture","uptime_seconds":123}
        job=s.enqueue("fixture-pad")
        deny(lambda:s.enqueue("fixture-pad"))
        deny(lambda:s.enqueue("fixture-phone","shell"))
        assert claim(b,bid) is None
        deny(lambda:s.status("fixture-phone",job))
        n=s.challenge(aid)["nonce"]
        deny(lambda:s.claim(aid,n,sign(b,"command-claim",aid,n)))
        sig=sign(a,"command-claim",aid,n)
        def attempt():
            try:return s.claim(aid,n,sig)
            except PermissionError:return None
        with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(lambda _:attempt(),range(2)))
        assert sum(x is not None for x in results)==1
        assert next(x for x in results if x)["id"]==job
        deny(lambda:s.claim(aid,n,sig))
        deny(lambda:complete(b,bid,job,obj))
        deny(lambda:complete(a,aid,job,{**obj,"battery_percent":101}))
        assert complete(a,aid,job,obj)["ok"]
        assert s.status("fixture-pad",job)=={"state":"completed","result":obj}
        assert complete(a,aid,job,obj)=={"ok":True}
        deny(lambda:complete(a,aid,job,{**obj,"battery_percent":73}))
        deny(lambda:complete(b,bid,job,obj))
        print("PASS identity, isolation, typed result, concurrent claim, exact result ACK and conflict denial")
        j=s.enqueue("fixture-pad")
        clock[0]+=46
        assert s.status("fixture-pad",j)["state"]=="expired"
        assert claim(a,aid) is None
        j=s.enqueue("fixture-pad")
        assert claim(a,aid)["id"]==j
        clock[0]+=46
        assert s.status("fixture-pad",j)["state"]=="unknown"
        deny(lambda:complete(a,aid,j,obj))
        j=s.enqueue("fixture-pad")
        assert claim(a,aid)["id"]==j
        assert reg.revoke("fixture-pad")
        deny(lambda:complete(a,aid,j,obj))
        deny(lambda:s.challenge(aid))
        deny(lambda:s.enqueue("fixture-pad"))
        deny(lambda:s.status("fixture-pad",j))
        print("PASS expiry, unknown outcome, no replay, revocation")
        print("NATIVE_COMMAND_CORE_PASS")
if __name__=="__main__":main()
