"""Loopback-only P7b transport prototype. Explicit paths, bounded JSON, no command API."""
import argparse,json
from pathlib import Path
import anyio,uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from agent_pairing import Store

def create_app(store):
    operations={"pair":(store.pair,("code","pub","sig")),"recover":(store.recover,("code","pub","sig")),"challenge":(store.challenge,("device_id",)),"heartbeat":(store.heartbeat,("device_id","nonce","sig"))}
    async def endpoint(request:Request):
        if request.headers.get("content-type","").split(";")[0]!="application/json":
            return JSONResponse({"error":"unsupported media"},415)
        data=bytearray()
        async for part in request.stream():
            data.extend(part)
            if len(data)>4096:return JSONResponse({"error":"too large"},413)
        try:
            doc=json.loads(data)
            fn,fields=operations[request.path_params["operation"]]
            if not isinstance(doc,dict) or set(doc)!=set(fields):raise ValueError("shape")
            result=await anyio.to_thread.run_sync(fn,*(doc[k] for k in fields))
        except (ValueError,TypeError,KeyError,UnicodeError):
            return JSONResponse({"error":"invalid request"},400)
        except PermissionError:
            return JSONResponse({"error":"not authorized"},403)
        return JSONResponse(result,headers={"Cache-Control":"no-store"})
    return Starlette(routes=[Route("/agent/v1/{operation}",endpoint,methods=["POST"])])

def main():
    p=argparse.ArgumentParser();p.add_argument("--db",type=Path,required=True);a=p.parse_args()
    uvicorn.run(create_app(Store(a.db)),host="127.0.0.1",port=18768,access_log=False,proxy_headers=False,limit_concurrency=16,ws="none")
if __name__=="__main__":main()
