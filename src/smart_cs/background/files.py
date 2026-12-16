"""Immutable, content-addressed inputs shared between Windows API and Linux worker."""
import asyncio
import hashlib
import os
import tempfile
from pathlib import Path
from smart_cs.settings import PROJECT_ROOT
from smart_cs.schemas.errors import ApplicationError

MAX_BYTES=25*1024*1024
EXTENSIONS={'.pdf','.html','.htm','.md','.txt'}


def _sha256_file(path):
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):
            digest.update(block)
    return digest.hexdigest()


class JobFiles:
    def __init__(self,root=PROJECT_ROOT):self.root=Path(root).resolve();self.base=self.root/'.local/background-jobs'
    def input(self,sha,extension):
        import re
        if not re.fullmatch('[a-f0-9]{64}',sha) or extension not in EXTENSIONS:raise ApplicationError('INVALID_JOB_ARTIFACT','文件标识无效。',422)
        path=(self.base/'inputs'/sha/('source'+extension)).resolve()
        if not path.is_relative_to(self.base.resolve()) or not path.is_relative_to(self.root):raise ApplicationError('UNSAFE_JOB_PATH','文件路径无效。',422)
        return path
    def store(self,data,extension):
        if extension not in EXTENSIONS or not data or len(data)>MAX_BYTES:raise ApplicationError('JOB_FILE_INVALID','请使用不超过25MiB的PDF、HTML、Markdown或TXT文件。',422)
        sha=hashlib.sha256(data).hexdigest();path=self.input(sha,extension);path.parent.mkdir(parents=True,exist_ok=True)
        fd,name=tempfile.mkstemp(prefix='staged-',dir=path.parent)
        try:
            with os.fdopen(fd,'wb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
            try:os.link(name,path)
            except FileExistsError:pass
        finally:Path(name).unlink(missing_ok=True)
        self.verify(sha,extension)
        return {'artifact_sha256':sha,'extension':extension,'bytes':len(data)}
    async def receive(self,chunks,extension):
        """Stream an upload to a staging file; memory use stays bounded by chunk size."""
        if extension not in EXTENSIONS:raise ApplicationError('JOB_FILE_INVALID','请使用不超过25MiB的PDF、HTML、Markdown或TXT文件。',422)
        staging=self.base/'staging';staging.mkdir(parents=True,exist_ok=True)
        fd,name=tempfile.mkstemp(prefix='upload-',dir=staging)
        size=0;digest=hashlib.sha256()
        try:
            with os.fdopen(fd,'wb') as stream:
                async for chunk in chunks:
                    if not chunk:continue
                    size+=len(chunk)
                    if size>MAX_BYTES:raise ApplicationError('JOB_FILE_TOO_LARGE','文件超过25MiB。',413)
                    digest.update(chunk);stream.write(chunk)
                stream.flush()
                await asyncio.to_thread(os.fsync,stream.fileno())
            if size==0:raise ApplicationError('JOB_FILE_INVALID','请使用不超过25MiB的PDF、HTML、Markdown或TXT文件。',422)
            sha=digest.hexdigest();path=self.input(sha,extension);path.parent.mkdir(parents=True,exist_ok=True)
            try:os.link(name,path)
            except FileExistsError:pass
            if path.stat().st_size!=size or await asyncio.to_thread(_sha256_file,path)!=sha:
                raise ApplicationError('JOB_ARTIFACT_CHANGED','任务文件缺失或校验不符。',409)
            return {'artifact_sha256':sha,'extension':extension,'bytes':size}
        finally:
            Path(name).unlink(missing_ok=True)
    def verify(self,sha,extension):
        path=self.input(sha,extension)
        if not path.is_file() or path.stat().st_size>MAX_BYTES or _sha256_file(path)!=sha:
            raise ApplicationError('JOB_ARTIFACT_CHANGED','任务文件缺失或校验不符。',409)
        return path
