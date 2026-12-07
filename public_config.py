"""Single installation origin for the standalone Android Native services.

All services and the APK must use the exact same HTTPS origin. No hosted
default, credentials, query, path, fragment, custom port or IP address.
"""
import os
import re

def validate_origin(value):
    if not isinstance(value, str) or not value.startswith("https://"):
        raise ValueError("Set BLAZAR_ANDROID_ORIGIN to https://your-public-dns-name")
    host=value[len("https://"):]
    labels=host.split(".")
    if len(host)>253 or len(labels)<2 or labels[-1].isdigit() or any(
        not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",label)
        for label in labels):
        raise ValueError("Expected lowercase HTTPS DNS origin without a path, port or credentials")
    return value

def require_origin():
    return validate_origin(os.environ.get("BLAZAR_ANDROID_ORIGIN",""))

if __name__=="__main__":
    print(require_origin())
