"""Resolve DB references through configured storage, never database URL hosts."""
from pathlib import Path
from urllib.parse import urlsplit, unquote
import io


def storage_key(reference, public_prefixes=()):
    value=str(reference or "")
    for prefix in public_prefixes:
        if value.startswith(prefix.rstrip("/")+"/"):
            value=value[len(prefix.rstrip("/"))+1:];break
    else:
        if "://" in value:
            path=urlsplit(value).path
            if not path.startswith(("/api/aicam-media/","/aicam-media/","/evidence/")):
                raise ValueError("UNTRUSTED_REFERENCE")
            value=path
        for prefix in ("/api/aicam-media/","/aicam-media/","/evidence/"):
            if value.startswith(prefix):value=value[len(prefix):];break
    value=unquote(value)
    if (not value or len(value)>1024 or any(c in value for c in "\\\x00:?#%")
            or any(ord(c)<32 for c in value) or any(x in {"",".",".."} for x in value.split("/"))):
        raise ValueError("UNSAFE_KEY")
    return value


def inspect_evidence(reference,storage,object_key=None,owners=(),client=None):
    result={"file_exists":None,"readable":False,"image_decodable":False,"storage_status":"NOT MEASURED"}
    try:
        key=storage_key(object_key or reference,storage.get("public_prefixes",[]))
        if owners and not (key.split('/')[0] in owners or any(key.startswith(f"snap_{o}_") for o in owners)):
            raise ValueError("OWNER_MISMATCH")
        maximum=int(storage.get("max_bytes",10*1024*1024))
        data=None
        root=storage.get("root")
        if root:
            root=Path(root).resolve(); path=(root/key).resolve()
            if not path.is_relative_to(root):raise ValueError("PATH_ESCAPE")
            result["file_exists"]=path.is_file()
            if path.is_file():
                with path.open('rb') as f:data=f.read(maximum+1)
        if data is None and storage.get("type")=="minio":
            if client is None:
                import os
                from minio import Minio
                client=Minio(storage["endpoint"],access_key=os.environ[storage["access_key_env"]],
                             secret_key=os.environ[storage["secret_key_env"]],secure=storage.get("secure",True))
            response=client.get_object(storage["bucket"],key)
            try:data=response.read(maximum+1)
            finally:response.close();response.release_conn()
            result["file_exists"]=True
        if data is None:result["storage_status"]="NOT_FOUND";return result
        result["readable"]=True
        if not 0<len(data)<=maximum:raise ValueError("EMPTY_OR_TOO_LARGE")
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            if im.width*im.height>20000000:raise ValueError('IMAGE_DIMENSIONS_TOO_LARGE')
            im.verify()
        result.update(image_decodable=True,storage_status="READABLE_IMAGE")
    except Exception as exc:
        result["storage_status"]=str(exc) if isinstance(exc,ValueError) else type(exc).__name__
    return result
