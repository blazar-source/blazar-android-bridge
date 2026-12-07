"""Loss before request and after commit; actual ASGI route, disposable registry only."""
import asyncio,hashlib,json,tempfile
from pathlib import Path
import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from agent_pairing import Store,digest
from native_commands import CommandStore
from command_transport import create_command_app
from test_native_commands import b64,sign

class FaultTransport(httpx.AsyncBaseTransport):
    def __init__(self,app,mode):
        self.inner=httpx.ASGITransport(app=app)
        self.mode=mode
        self.requests=[]
    async def handle_async_request(self,request):
        if request.url.path.endswith("/result"):
            self.requests.append(await request.aread())
            if len(self.requests)==1 and self.mode=="before":
                raise httpx.ConnectError("fixture request lost",request=request)
            response=await self.inner.handle_async_request(request)
            if len(self.requests)==1 and self.mode=="after":
                assert response.status_code==200
                await response.aclose()
                raise httpx.ReadError("fixture response lost",request=request)
            return response
        return await self.inner.handle_async_request(request)
    async def aclose(self):
        await self.inner.aclose()

async def exercise(mode):
    with tempfile.TemporaryDirectory() as tmp:
        reg=Store(Path(tmp)/"fixture.sqlite3")
        key=ec.generate_private_key(ec.SECP256R1())
        pub=key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
        code=reg.issue("fixture-pad")
        dev=reg.pair(code,b64(pub),sign(key,"pair",digest(code),hashlib.sha256(pub).hexdigest()))["device_id"]
        queue=CommandStore(reg)
        transport=FaultTransport(create_command_app(queue,wait_seconds=.05,poll_interval=.02),mode)
        job=queue.enqueue("fixture-pad","file_write",{"path":"fixture.bin","offset":0,"data":"eA=="})
        async with httpx.AsyncClient(transport=transport,base_url="http://fixture") as client:
            r=await client.post("/agent/v2/challenge",json={"device_id":dev})
            n=r.json()["nonce"]
            r=await client.post("/agent/v2/wait",json={"device_id":dev,"nonce":n,"sig":sign(key,"command-claim",dev,n)})
            assert r.json()["command"]["id"]==job
            # One synthetic local effect, not an actual Android operation.
            effect=Path(tmp)/"effect"
            with effect.open("xb") as f:f.write(b"x")
            raw=b'{"written":1,"offset":1}'
            body=json.dumps({"device_id":dev,"job_id":job,"payload":b64(raw),
                "sig":sign(key,"command-result",dev,job,hashlib.sha256(raw).hexdigest())}).encode()
            async def submit():
                return await client.post("/agent/v2/result",content=body,headers={"Content-Type":"application/json"})
            try:await submit()
            except httpx.TransportError:pass
            else:raise AssertionError("fault not applied")
            assert queue.status("fixture-pad",job)["state"]==("delivered" if mode=="before" else "completed")
            assert (await submit()).json()=={"ok":True}
            assert transport.requests==[body,body]
            assert effect.read_bytes()==b"x"
            assert queue.status("fixture-pad",job)=={"state":"completed","result":{"written":1,"offset":1}}
            with reg.db() as c:
                assert c.execute("select count(*) from native_result_acks").fetchone()[0]==1
                assert c.execute("select result from native_commands where id=?",(job,)).fetchone()[0] is None
            r=await client.post("/agent/v2/challenge",json={"device_id":dev})
            n=r.json()["nonce"]
            r=await client.post("/agent/v2/wait",json={"device_id":dev,"nonce":n,"sig":sign(key,"command-claim",dev,n)})
            assert r.json()=={"command":None}
            print("HTTP_RESULT_LOSS_"+mode.upper()+"_PASS")

async def main():
    await exercise("before")
    await exercise("after")

if __name__=="__main__":asyncio.run(main())
