"""Pinned offline Shizuku SDK inputs; no implicit downloads or dependency substitutions."""
from pathlib import Path
import hashlib,io,zipfile

VERSION="13.1.5"
AARS={
    "api":"4def9bde498ef8626614c2fc5db9af4749c86f16f6c33e3f5658d35e70bab59b",
    "provider":"b0f18cd9812464ec171c53cac93a819fe411718a3965c311f01eb4de265381b3",
    "aidl":"33fe7191cdd69fcb66d649264f3b0c47acb2f3d6343afc05b98dbbff6f221963",
    "shared":"4659642c9339be0a26e9c65bb8648f7ad6d8f4a465f557993ccbc78802381635",
}
ANNOTATION_SHA256="97dc45afefe3a1e421da42b8b6e9f90491477c45fc6178203e3a5e8a05ee8553"
def verified(path,digest):
    data=path.read_bytes()
    if hashlib.sha256(data).hexdigest()!=digest:
        raise RuntimeError("SDK integrity mismatch: "+path.name)
    return data
def prepare(out):
    root=Path(out)/"shizuku-sdk"
    jars=[]
    for name,digest in AARS.items():
        aar=root/f"{name}-{VERSION}.aar"
        if not aar.is_file():
            raise RuntimeError(f"Missing {aar.name}; obtain the pinned dev.rikka.shizuku artifact from Maven Central")
        data=verified(aar,digest)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if z.testzip() is not None:raise RuntimeError("Bad AAR")
            jar=root/f"{name}-{VERSION}.jar"
            jar.write_bytes(z.read("classes.jar"))
        jars.append(jar)
    annotation=root/"annotation-1.3.0.jar"
    if not annotation.is_file():
        candidates=(Path.home()/".gradle/caches/modules-2/files-2.1/androidx.annotation/annotation/1.3.0").glob("*/annotation-1.3.0.jar")
        for candidate in candidates:
            if hashlib.sha256(candidate.read_bytes()).hexdigest()==ANNOTATION_SHA256:
                annotation.write_bytes(candidate.read_bytes());break
    verified(annotation,ANNOTATION_SHA256)
    jars.append(annotation)
    return jars
