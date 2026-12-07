"""Linux-only real Unix socket acceptance with isolated fixture registry."""
import os,asyncio,tempfile,stat
from pathlib import Path
from test_command_ipc import fixture
from command_service import application
from command_ipc import CommandClient
async def main():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        store,key,dev,_=fixture(root)
        sock=root/"commands.sock"
        app=application(store,sock,os.getuid())
        async with app.router.lifespan_context(app):
            assert stat.S_IMODE(sock.stat().st_mode)==0o660
            client=CommandClient(sock)
            j=await asyncio.to_thread(client._rpc,{"op":"submit","alias":"poco-pad"})
            r=await asyncio.to_thread(client._rpc,{"op":"status","alias":"poco-pad","job":j["job"]})
            assert r["state"]=="queued"
        assert not sock.exists()
        app=application(store,sock,os.getuid()+1)
        async with app.router.lifespan_context(app):
            try:await asyncio.to_thread(client._rpc,{"op":"status","alias":"poco-pad","job":j["job"]})
            except (OSError,RuntimeError):pass
            else:raise AssertionError("Unexpected peer accepted")
        print("NATIVE_COMMAND_LINUX_SOCKET_PASS")
if __name__=="__main__":asyncio.run(main())
