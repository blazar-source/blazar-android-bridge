"""Fixture IPC and agent roundtrip, no production socket."""
import base64,hashlib,json,tempfile,socket,threading,time,asyncio
from pathlib import Path
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from agent_pairing import Store,digest
from native_commands import CommandStore
from test_native_commands import b64,sign
from command_ipc import CommandClient,serve_connection
from command_transport import create_command_app
import httpx

def fixture(root):
    reg=Store(root/"fixture.sqlite3")
    key=ec.generate_private_key(ec.SECP256R1())
    pub=key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
    code=reg.issue("poco-pad")
    dev=reg.pair(code,b64(pub),sign(key,"pair",digest(code),hashlib.sha256(pub).hexdigest()))["device_id"]
    store=CommandStore(reg)
    def connect():
        a,b=socket.socketpair()
        threading.Thread(target=serve_connection,args=(b,store),daemon=True).start()
        return a
    return store,key,dev,CommandClient(root/"unused.sock",connector=connect)

def main():
    with tempfile.TemporaryDirectory() as tmp:
        store,key,dev,client=fixture(Path(tmp))
        obj={"battery_percent":73,"android_release":"16","model":"Fixture tablet","uptime_seconds":456}
        def agent():
            async def run():
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_command_app(store,wait_seconds=2)),base_url="http://test") as h:
                    r=await h.post("/agent/v2/challenge",json={"device_id":dev})
                    n=r.json()["nonce"]
                    r=await h.post("/agent/v2/wait",json={"device_id":dev,"nonce":n,"sig":sign(key,"command-claim",dev,n)})
                    job=r.json()["command"]["id"]
                    raw=json.dumps(obj).encode()
                    r=await h.post("/agent/v2/result",json={"device_id":dev,"job_id":job,"payload":b64(raw),"sig":sign(key,"command-result",dev,job,hashlib.sha256(raw).hexdigest())})
                    assert r.status_code==200
            asyncio.run(run())
        t=threading.Thread(target=agent);t.start()
        assert client.diagnostics("poco-pad")=={"state":"completed","result":obj}
        t.join()
        assert client.diagnostics("poco-phone")=={"state":"rejected","result":None,"reason":"not_authorized"}
        # Lose the submission response after the queue commit, not before it.
        original=client._rpc
        sent=[]
        def drop_reply(doc):
            response=original(doc)
            if doc["op"]=="submit":
                sent.append(doc["job"])
                raise OSError("fixture lost acknowledgement")
            return response
        client._rpc=drop_reply
        lost=client.diagnostics("poco-pad")
        client._rpc=original
        assert lost["state"]=="submission_unconfirmed" and sent==[lost["job_id"]]
        assert client.command_status("poco-pad",lost["job_id"])["state"]=="queued"
        assert client.diagnostics("poco-pad")=={"state":"rejected","result":None,"reason":"busy"}
        try:
            store.enqueue("poco-pad",job_id=lost["job_id"])
            raise AssertionError("duplicate receipt was accepted")
        except ValueError:pass
        assert client.command_status("poco-pad",lost["job_id"])["state"]=="queued"
        print("LOST_SUBMISSION_RECEIPT_AND_BUSY_PASS")
        print("NATIVE_COMMAND_IPC_ROUNDTRIP_PASS")
if __name__=="__main__":main()
