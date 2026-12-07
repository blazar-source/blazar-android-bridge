"""Build the standalone Android Agent using an explicit owner origin and signing key.

No hosted default, no automatic key generation or downloading during build.
The caller supplies Android SDK 36, JDK and verified Shizuku SDK artifacts.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent))
from public_config import require_origin
from shizuku_sdk import prepare

origin=require_origin()
sdk=Path(os.environ["ANDROID_HOME"]).resolve()
tools=sdk/"build-tools"/"36.0.0"
jar=sdk/"platforms"/"android-36"/"android.jar"
out=ROOT/"build"
out.mkdir(exist_ok=True)
key=Path(os.environ["BLAZAR_KEYSTORE"]).expanduser().resolve()
alias=os.environ["BLAZAR_KEY_ALIAS"]
if not key.is_file() or not alias or not os.environ.get("BLAZAR_STORE_PASS"):
    raise SystemExit("Set BLAZAR_KEYSTORE, BLAZAR_KEY_ALIAS and BLAZAR_STORE_PASS")
if not jar.is_file():raise SystemExit("Android SDK platform 36 required")

def tool(name):
    return tools/(name+".exe" if os.name=="nt" else name)
def run(*args):
    subprocess.run([str(x) for x in args],check=True)

sdk_jars=prepare(out)
for p in (out/"assets",out/"classes",out/"dex",out/"generated"):
    if p.exists():shutil.rmtree(p)
    p.mkdir()
assets=out/"assets"
shutil.copyfile(ROOT/"assets"/"workload_runner.py",assets/"workload_runner.py")
generated=out/"generated"/"PublicOrigin.java"
generated.write_text('package com.blazar.android.agent;\nfinal class PublicOrigin { static final String VALUE="'+origin+'"; }\n',encoding="utf-8")
classes=out/"classes"
dex=out/"dex"
run(tool("aapt2"),"compile","--dir",ROOT/"res","-o",out/"compiled-resources.zip")
run(tool("aapt2"),"link","-I",jar,"--manifest",ROOT/"AndroidManifest.xml","-A",assets,"-o",out/"resources.apk",out/"compiled-resources.zip")
run("javac","--release","8","-encoding","UTF-8","-classpath",os.pathsep.join(str(x) for x in [jar,*sdk_jars]),"-d",classes,*sorted(ROOT.glob("src/**/*.java")),generated)
run("java","-cp",tools/"lib"/"d8.jar","com.android.tools.r8.D8","--lib",jar,"--min-api","33","--output",dex,*sorted(classes.glob("**/*.class")),*sdk_jars)
shutil.copyfile(out/"resources.apk",out/"unsigned.apk")
with zipfile.ZipFile(out/"unsigned.apk","a",compression=zipfile.ZIP_DEFLATED) as z:
    for p in sorted(dex.glob("classes*.dex")):z.write(p,p.name)
run(tool("zipalign"),"-f","4",out/"unsigned.apk",out/"aligned.apk")
args=["java","-jar",tools/"lib"/"apksigner.jar","sign","--ks",key,"--ks-pass","env:BLAZAR_STORE_PASS","--ks-key-alias",alias]
if os.environ.get("BLAZAR_KEY_PASS"):args+=["--key-pass","env:BLAZAR_KEY_PASS"]
run(*args,"--out",out/"blazar-agent.apk",out/"aligned.apk")
run("java","-jar",tools/"lib"/"apksigner.jar","verify","--verbose",out/"blazar-agent.apk")
print("Standalone APK ready:",out/"blazar-agent.apk","origin:",origin)
