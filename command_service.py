"""P7d isolated service entry point; Unix IPC is not an HTTP route."""
import argparse,asyncio,json,os,socket,struct,stat
from pathlib import Path
import anyio,uvicorn
from contextlib import asynccontextmanager
from agent_pairing import Store
from native_commands import CommandStore
from command_transport import create_command_app
from command_ipc import dispatch
from control_contract import DeviceBusy

def application(store,path,owner_uid):
    path=Path(path)
    app=create_command_app(store)
    @asynccontextmanager
    async def lifespan(app):
        if path.exists() or path.is_symlink():
            raise RuntimeError("Existing command socket; inspect before restarting")
        slots=asyncio.Semaphore(8)
        async def handle(reader,writer):
            try:
                sock=writer.get_extra_info("socket")
                _,uid,_=struct.unpack("3i",sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                if uid!=owner_uid:return
                if slots.locked():return
                async with slots:
                    try:
                        raw=await asyncio.wait_for(reader.readline(),3)
                        if len(raw)>65536 or not raw.endswith(b"\n"):raise ValueError()
                        result={"ok":True,"data":await anyio.to_thread.run_sync(dispatch,store,json.loads(raw),frozenset(app.state.active_waits))}
                    except PermissionError:result={"ok":False,"error":"not_authorized"}
                    except DeviceBusy:result={"ok":False,"error":"busy"}
                    except RuntimeError:result={"ok":False,"error":"unavailable"}
                    except (ValueError,TypeError,KeyError,UnicodeError):result={"ok":False,"error":"invalid_request"}
                    writer.write(json.dumps(result,separators=(",",":"),ensure_ascii=False).encode()+b"\n")
                    await asyncio.wait_for(writer.drain(),3)
            except (OSError,TimeoutError):pass
            finally:writer.close()
        server=await asyncio.start_unix_server(handle,path=str(path),limit=65536)
        try:
            os.chmod(path,0o660)
            yield
        finally:
            server.close();await server.wait_closed()
            if path.exists() and stat.S_ISSOCK(path.lstat().st_mode):path.unlink()
    app.router.lifespan_context=lifespan
    return app

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--db",type=Path,required=True);p.add_argument("--socket",type=Path,required=True)
    p.add_argument("--mcp-uid",type=int,required=True)
    a=p.parse_args()
    if not hasattr(socket,"SO_PEERCRED"):p.error("Linux peer credentials required")
    uvicorn.run(application(CommandStore(Store(a.db)),a.socket,a.mcp_uid),host="127.0.0.1",port=18770,
                access_log=False,proxy_headers=False,ws="none",limit_concurrency=24)
if __name__=="__main__":main()
