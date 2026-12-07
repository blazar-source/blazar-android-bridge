"""Local P7d transport candidate, no production routes or operator endpoint."""
import asyncio,json,time
from control_contract import MAX_BODY
import anyio
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

def create_command_app(store,wait_seconds=55,poll_interval=.5):
    if not 0<wait_seconds<=55 or not .02<=poll_interval<=1:raise ValueError("Invalid wait settings")
    active=set()
    operations={"challenge":{"device_id"},"wait":{"device_id","nonce","sig"},"result":{"device_id","job_id","payload","sig"}}
    async def endpoint(request):
        operation=request.path_params["operation"]
        if operation not in operations:return JSONResponse({"error":"not found"},404)
        if request.headers.get("content-type","").split(";")[0]!="application/json":
            return JSONResponse({"error":"unsupported media"},415)
        data=bytearray()
        async for part in request.stream():
            data.extend(part)
            if len(data)>(MAX_BODY if operation=='result' else 8192):return JSONResponse({"error":"too large"},413)
        try:
            doc=json.loads(data)
            if not isinstance(doc,dict) or set(doc)!=operations[operation] or any(not isinstance(v,str) for v in doc.values()):
                raise ValueError("Invalid shape")
            dev=doc["device_id"]
            if operation=="challenge":
                result=await anyio.to_thread.run_sync(store.challenge,dev)
            elif operation=="result":
                result=await anyio.to_thread.run_sync(store.complete,dev,doc["job_id"],doc["payload"],doc["sig"])
            else:
                await anyio.to_thread.run_sync(store.authenticate_claim,dev,doc["nonce"],doc["sig"])
                if dev in active:return JSONResponse({"error":"wait already active"},409)
                if len(active)>=12:return JSONResponse({"error":"busy"},503)
                active.add(dev)
                try:
                    until=time.monotonic()+wait_seconds
                    while True:
                        if await request.is_disconnected():return JSONResponse({"error":"disconnected"},499)
                        job=await anyio.to_thread.run_sync(store.take_authenticated,dev)
                        if job is not None or time.monotonic()>=until:break
                        await asyncio.sleep(poll_interval)
                    result={"command":job}
                finally:active.discard(dev)
        except (ValueError,TypeError,KeyError,UnicodeError):return JSONResponse({"error":"invalid request"},400)
        except PermissionError:return JSONResponse({"error":"not authorized"},403)
        except RuntimeError:return JSONResponse({"error":"unavailable"},503)
        return JSONResponse(result,headers={"Cache-Control":"no-store"})
    app=Starlette(routes=[Route("/agent/v2/{operation}",endpoint,methods=["POST"])])
    app.state.active_waits=active
    return app
