"""Structured Android admin contract, strict validation and signed receipt fixtures."""
import hashlib,json
from copy import deepcopy
from tempfile import TemporaryDirectory
from pathlib import Path
from control_contract import args_for,result_for
from test_command_ipc import fixture
from test_native_commands import sign,b64
PKG="org.example.fixture"
DEVICE=dict(action="device_resources",package="",backend="native",details=dict(memory_total_bytes=8589934592,memory_available_bytes=4294967296,memory_low_threshold_bytes=268435456,low_memory=False,logical_processors_available=8,uptime_seconds=1000,battery_percent=64,battery_temperature_deci_c=315,battery_voltage_mv=4000,battery_current_now_ua=-300000,charging=False))
PROFILE=dict(action="app_profile",package=PKG,backend="shizuku_adb",details=dict(version_name="1.2",version_code=42,min_sdk=23,target_sdk=36,installed=True,hidden=False,suspended=False,stopped=False,enabled_state=0,requested_permissions=["android.permission.CAMERA"],install_permissions={},runtime_permissions={"android.permission.CAMERA":False}))
RESOURCES=dict(action="app_resources",package=PKG,backend="shizuku_adb",details=dict(process_count=2,pss_kib=50,rss_kib=70,swap_pss_kib=3,cpu_percent=12.5,cpu_sample_age_ms=500,cpu_sample_duration_ms=5000))
def deny(fn):
    try:fn()
    except (ValueError,TypeError):return
    raise AssertionError("Expected denial")
def replace(obj,**kwargs):
    out=deepcopy(obj);out["details"].update(kwargs);return out
def main():
    for obj in (DEVICE,PROFILE,RESOURCES,replace(DEVICE,battery_percent=None,battery_current_now_ua=None),replace(RESOURCES,cpu_percent=None,cpu_sample_age_ms=None,cpu_sample_duration_ms=None),replace(RESOURCES,process_count=0,pss_kib=None,rss_kib=None,swap_pss_kib=None,cpu_percent=None,cpu_sample_age_ms=None,cpu_sample_duration_ms=None)):
        a={k:obj[k] for k in ("action","package")}
        assert args_for("admin",a)==a
        assert result_for("admin",obj)==obj
    for obj in (dict(DEVICE,backend="shizuku_adb"),dict(PROFILE,backend="native"),dict(PROFILE,uid=0),replace(DEVICE,battery_percent=101),replace(DEVICE,memory_available_bytes=10**14),replace(DEVICE,charging=1),replace(PROFILE,version_name="a\nb"),replace(PROFILE,runtime_permissions={"android.permission.CAMERA":"false"}),replace(PROFILE,requested_permissions=["x","x"]),replace(PROFILE,enabled_state=5),replace(PROFILE,private_path="/data/private"),replace(RESOURCES,cpu_percent=float("nan")),replace(RESOURCES,cpu_percent=13000),replace(RESOURCES,cpu_sample_age_ms=300001),replace(RESOURCES,process_count=0),replace(RESOURCES,pss_kib=None)):
        deny(lambda:result_for("admin",obj))
    for action,pkg in (("app_resources","x;id"),("device_resources",PKG),("app_profile",""),("app_disable","com.blazar.android.agent")):
        deny(lambda:args_for("admin",dict(action=action,package=pkg)))
    assert args_for("admin",dict(action="app_profile",package="com.blazar.android.agent"))
    with TemporaryDirectory() as tmp:
        store,key,dev,client=fixture(Path(tmp))
        for obj in (DEVICE,PROFILE,RESOURCES):
            args={k:obj[k] for k in ("action","package")}
            job=client._rpc({"op":"submit","alias":"poco-pad","operation":"admin","args":args})["job"]
            nonce=store.challenge(dev)["nonce"]
            cmd=store.claim(dev,nonce,sign(key,"command-claim",dev,nonce))
            assert cmd["args"]==args
            raw=json.dumps(obj).encode()
            assert store.complete(dev,job,b64(raw),sign(key,"command-result",dev,job,hashlib.sha256(raw).hexdigest()))["ok"]
            assert client._rpc({"op":"status","alias":"poco-pad","job":job})["result"]==obj
            with store.registry.db() as db:assert db.execute("SELECT result FROM native_commands WHERE id=?",(job,)).fetchone()[0] is None
    print("ADMIN_STRUCTURED_CONTRACT_AND_SIGNED_RECEIPTS_PASS")
if __name__=="__main__":main()
