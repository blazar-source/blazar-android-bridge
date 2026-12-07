"""Signed old/new device_info with bounded trace, using disposable state only."""
import asyncio
import hashlib
import json
import os
import tempfile
from pathlib import Path
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from agent_pairing import Store,digest
from native_commands import CommandStore
from test_native_commands import b64,sign

def main():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        registry=Store(root/"fixture.sqlite3")
        key=ec.generate_private_key(ec.SECP256R1())
        pub=key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
        code=registry.issue("fixture-pad")
        dev=registry.pair(code,b64(pub),sign(key,"pair",digest(code),hashlib.sha256(pub).hexdigest()))["device_id"]
        store=CommandStore(registry,lambda:10000)
        old=dict(agent_version="0.10.0-dev",android_release="16",sdk=36,model="Fixture",
                 battery_percent=73,storage_total=100000,storage_free=50000,screen_width=3200,screen_height=2136,
                 accessibility=True,screen_sharing=False,all_files=True,termux_installed=True,
                 termux_permission=True,apk_install_permission=True)
        rows=[dict(receipt_sha256="%064x"%i,phase="acknowledged",updated_ms=1000+i,
                   seen=63,attempts=4,http_status=200) for i in range(32)]
        new=dict(old,agent_version="0.10.2-dev",delivery_trace=dict(version=1,capacity=32,retention_s=86400,records=rows))
        jobs=[]
        for info in (old,new):
            job=store.enqueue("fixture-pad","device_info",{})
            nonce=store.challenge(dev)["nonce"]
            assert store.claim(dev,nonce,sign(key,"command-claim",dev,nonce))["id"]==job
            def signed(obj):
                raw=json.dumps(obj,separators=(",",":")).encode()
                return dev,job,b64(raw),sign(key,"command-result",dev,job,hashlib.sha256(raw).hexdigest())
            if info is new:
                bad=dict(new,delivery_trace=dict(new["delivery_trace"],records=rows+[rows[0]]))
                try:store.complete(*signed(bad))
                except ValueError:pass
                else:raise AssertionError("Oversized trace accepted")
                assert store.status("fixture-pad",job)["state"]=="delivered"
                with registry.db() as c:
                    assert c.execute("select count(*) from native_result_acks where id=?",(job,)).fetchone()[0]==0
            envelope=signed(info)
            assert store.complete(*envelope)=={"ok":True}
            assert store.complete(*envelope)=={"ok":True}
            assert store.status("fixture-pad",job)=={"state":"completed","result":info}
            with registry.db() as c:
                assert c.execute("select result from native_commands where id=?",(job,)).fetchone()[0] is None
            jobs.append((job,info))
        print("SIGNED_LEGACY_AND_MAX_TRACE_ACK_NO_PAYLOAD_PERSISTENCE_PASS")
        if os.name!="nt":
            from command_service import application
            from command_ipc import CommandClient
            async def socket_check():
                sock=root/"commands.sock"
                app=application(store,sock,os.getuid())
                async with app.router.lifespan_context(app):
                    client=CommandClient(sock)
                    for job,info in jobs:
                        receipt=await asyncio.to_thread(client._rpc,{"op":"status","alias":"fixture-pad","job":job})
                        assert receipt=={"state":"completed","result":info}
                assert not sock.exists()
            asyncio.run(socket_check())
            print("REAL_LINUX_UNIX_SOCKET_TRACE_ROUNDTRIP_PASS")
        else:print("POSIX_SOCKET_NOT_APPLICABLE")

if __name__=="__main__":main()
