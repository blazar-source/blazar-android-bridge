"""Fetch only the pinned SDK dependencies with SHA-256 verification.

Run explicitly before build. Existing files are verified, never overwritten.
Third-party dependencies are not redistributed by this source release.
"""
import hashlib
from pathlib import Path
import urllib.request
from urllib.parse import urlsplit
from shizuku_sdk import AARS,VERSION,ANNOTATION_SHA256
root=Path(__file__).resolve().parent/"build"/"shizuku-sdk"
root.mkdir(parents=True,exist_ok=True)
entries=[(f"{name}-{VERSION}.aar",f"https://repo.maven.apache.org/maven2/dev/rikka/shizuku/{name}/{VERSION}/{name}-{VERSION}.aar",digest) for name,digest in AARS.items()]
entries.append(("annotation-1.3.0.jar","https://dl.google.com/dl/android/maven2/androidx/annotation/annotation/1.3.0/annotation-1.3.0.jar",ANNOTATION_SHA256))
for name,url,digest in entries:
    path=root/name
    if path.exists():
        data=path.read_bytes()
    else:
        with urllib.request.urlopen(url,timeout=30) as response:
            if urlsplit(response.geturl()).scheme!="https":
                raise RuntimeError("HTTPS required")
            data=response.read(8*1024*1024+1)
        if len(data)>8*1024*1024 or hashlib.sha256(data).hexdigest()!=digest:
            raise RuntimeError("Pinned artifact mismatch: "+name)
        with path.open("xb") as f:f.write(data)
    if hashlib.sha256(data).hexdigest()!=digest:
        raise RuntimeError("Existing artifact mismatch: "+name)
    print("verified",name)
