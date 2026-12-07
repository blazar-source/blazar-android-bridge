"""Fixture HTTP integration tests; no public routes or real devices."""
import asyncio,tempfile,hashlib,json
from pathlib import Path
import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from test_native_commands import b64,sign
from agent_pairing import Store,digest
from native_commands import CommandStore
from command_transport import create_command_app

async def main():
    with tempfile.TemporaryDirectory() as tmp:
        reg=Store(Path(tmp)/"fixture.sqlite3")
        key=ec.generate_private_key(ec.SECP256R1())
        pub=key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
        code=reg.issue("fixture-pad")
        dev=reg.pair(code,b64(pub),sign(key,"pair",digest(code),hashlib.sha256(pub).hexdigest()))["device_id"]
        queue=CommandStore(reg)
        app=create_command_app(queue,wait_seconds=.35,poll_interval=.05)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test") as client:
            async def post(op,data):return await client.post("/agent/v2/"+op,json=data)
            async def wait_body():
                r=await post("challenge",{"device_id":dev});assert r.status_code==200
                n=r.json()["nonce"]
                return {"device_id":dev,"nonce":n,"sig":sign(key,"command-claim",dev,n)}
            body=await wait_body()
            task=asyncio.create_task(post("wait",body))
            await asyncio.sleep(.1)
            from command_ipc import dispatch
            assert dispatch(queue,{"op":"connection","alias":"fixture-pad"},frozenset(app.state.active_waits))=={"state":"listening","listening":True}
            assert dispatch(queue,{"op":"connection","alias":"missing"},frozenset(app.state.active_waits))["state"]=="not_enrolled"
            job=queue.enqueue("fixture-pad")
            response=await task
            assert response.status_code==200,response.text
            assert response.json()["command"]["id"]==job
            assert dispatch(queue,{"op":"connection","alias":"fixture-pad"},frozenset(app.state.active_waits))=={"state":"no_active_wait","listening":False}
            assert (await post("wait",body)).status_code==403
            obj={"battery_percent":50,"android_release":"16","model":"Fixture","uptime_seconds":456}
            raw=json.dumps(obj).encode()
            result={"device_id":dev,"job_id":job,"payload":b64(raw),"sig":sign(key,"command-result",dev,job,hashlib.sha256(raw).hexdigest())}
            assert (await post("result",result)).status_code==200
            assert queue.status("fixture-pad",job)["result"]==obj
            assert (await post("result",result)).status_code==200
            changed=json.dumps({**obj,"battery_percent":51}).encode()
            conflict={**result,"payload":b64(changed),"sig":sign(key,"command-result",dev,job,hashlib.sha256(changed).hexdigest())}
            assert (await post("result",conflict)).status_code==403
            r=await post("wait",await wait_body());assert r.json()=={"command":None}
            body=await wait_body()
            task=asyncio.create_task(post("wait",body));await asyncio.sleep(.1)
            reg.revoke("fixture-pad")
            assert (await task).status_code==403
            assert dispatch(queue,{"op":"connection","alias":"fixture-pad"},frozenset(app.state.active_waits))=={"state":"revoked","listening":False}
            assert (await post("enqueue",{})).status_code==404
            assert (await post("challenge",{})).status_code==400
            print("NATIVE_COMMAND_HTTP_FIXTURE_PASS")
if __name__=="__main__":asyncio.run(main())
