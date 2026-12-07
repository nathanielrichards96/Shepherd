"""Lossless catalogue cache, tied to source bytes, validation rules and Python version.

No executable serialization: data-only marshal (allow_code=False rejects code objects),
loaded with GC paused (about 0.7 s instead of 6 s for JSON). The original imported library remains authoritative.
Identical recorded examples share one pool entry, as in stats.load_stats.
"""
import gzip
import hashlib
import json
import importlib
import logging
import marshal
import os
from pathlib import Path
import sys
import time
import uuid
import zlib

VERSION=2
MAX_COMPRESSED=128*1024*1024
MAX_JSON=512*1024*1024
SHARED={'own','enemy','level','map','source','name','raw','kind','type','player','stamp','selection_policy'}


def rules_digest():
    result=hashlib.sha256()
    for name in ('catalog_cache.py','data_audit.py','stats.py','library.py'):
        result.update(name.encode())
        path=Path(__file__).with_name(name)
        if path.is_file():result.update(path.read_bytes())
        else:
            module=importlib.import_module('zhcoach.'+name[:-3])
            code=module.__loader__.get_code(module.__name__)
            if code is None:raise ValueError('Validation code fingerprint unavailable')
            result.update(marshal.dumps(code))
    return result.hexdigest()


def file_stamp(path):
    info=path.stat()
    return (info.st_size,info.st_mtime_ns,info.st_ctime_ns)


def source_digest(path):
    result=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):result.update(chunk)
    return result.hexdigest()


def intern_labels(obj):
    for key in SHARED.intersection(obj):
        if isinstance(obj[key],str):obj[key]=sys.intern(obj[key])
    return obj


def pack(data,report):
    examples=[];indices={};records=[]
    for row in data['rows']:
        example=row['example'];identity=id(example)
        if identity not in indices:
            indices[identity]=len(examples);examples.append(example)
        records.append([{k:v for k,v in row.items() if k!='example'},indices[identity]])
    return {'metadata':{k:v for k,v in data.items() if k!='rows'},
            'examples':examples,'records':records,'report':report}


def unpack(payload):
    examples=payload['examples'];records=payload['records'];report=payload['report']
    if not isinstance(examples,list) or not all(isinstance(ex,dict) for ex in examples):raise ValueError('Invalid example pool')
    rows=[]
    for fields,ref in records:
        if not isinstance(fields,dict) or 'example' in fields or type(ref) is not int or not 0<=ref<len(examples):
            raise ValueError('Invalid catalogue reference')
        rows.append(dict(fields,example=examples[ref]))
    if (report['successfully_imported']!=len(rows) or report['valid_timed_openings']!=len(rows)
            or report['records_found']!=len(rows)+report['records_rejected']):raise ValueError('Invalid cached audit counts')
    return dict(payload['metadata'],rows=rows),report


def read_cache(path,source,rules):
    if path.stat().st_size>MAX_COMPRESSED+4096:raise ValueError('Cache exceeds size limit')
    with path.open('rb') as stream:
        header=json.loads(stream.readline(4096));compressed=stream.read(MAX_COMPRESSED+1)
    if (header['version']!=VERSION or header['source']!=source or header['rules']!=rules
            or header.get('marshal')!=marshal.version or header.get('python')!=list(sys.version_info[:2])):
        raise ValueError('Source or validation rules changed')
    if len(compressed)>MAX_COMPRESSED or hashlib.sha256(compressed).hexdigest()!=header['sha256']:
        raise ValueError('Cache checksum mismatch')
    decoder=zlib.decompressobj()
    raw=decoder.decompress(compressed,MAX_JSON+1)
    if len(raw)>MAX_JSON or decoder.unconsumed_tail or decoder.unused_data or not decoder.eof:
        raise ValueError('Invalid compressed catalogue')
    import gc
    paused=gc.isenabled();gc.disable()  # ~40k nested rows: collector passes dominate load time.
    try:
        payload=marshal.loads(raw,allow_code=False);del raw
        if not isinstance(payload,dict):raise ValueError('Invalid catalogue payload')
        return unpack(payload)
    finally:
        if paused:gc.enable()


def write_cache(path,source,rules,data,report):
    payload=marshal.dumps(pack(data,report))
    if len(payload)>MAX_JSON:raise ValueError('Catalogue exceeds cache size limit')
    compressed=zlib.compress(payload,1)
    if len(compressed)>MAX_COMPRESSED:raise ValueError('Compressed catalogue exceeds size limit')
    header={'version':VERSION,'source':source,'rules':rules,'marshal':marshal.version,'python':list(sys.version_info[:2]),
            'sha256':hashlib.sha256(compressed).hexdigest()}
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with temporary.open('xb') as stream:
            stream.write(json.dumps(header).encode()+b'\n');stream.write(compressed)
            stream.flush();os.fsync(stream.fileno())
        os.replace(temporary,path)
    finally:
        temporary.unlink(missing_ok=True)


def load_validated_stats(folder,write=True):
    from .stats import load_stats
    from .data_audit import validate
    folder=Path(folder);source=folder/'data/openings.json'
    cache=folder/'reports/cache/openings-v1.cache'
    started=time.perf_counter();logger=logging.getLogger('zhcoach.data')
    before=file_stamp(source) if source.exists() else None
    source_hash=source_digest(source) if before else None
    if before and file_stamp(source)!=before:raise ValueError('Catalogue changed while being read')
    try:rules=rules_digest()
    except (OSError,ValueError,AttributeError,ImportError):
        rules=None;logger.warning('startup_catalog_cache_rules_unavailable_using_full_validation')
    if before and rules:
        try:
            data,report=read_cache(cache,source_hash,rules)
            if file_stamp(source)!=before:raise ValueError('Catalogue changed while cache loaded')
            logger.info('startup_catalog_loaded cache=hit elapsed_seconds=%.3f rows=%s',time.perf_counter()-started,len(data['rows']))
            return data,report
        except (OSError,ValueError,KeyError,TypeError,IndexError,zlib.error):
            logger.info('startup_catalog_cache_miss',exc_info=False)
    data=load_stats(folder);data['rows'],report=validate(data)
    if before and file_stamp(source)!=before:raise ValueError('Catalogue changed during validation')
    if before and write and rules:
        # Cache maintenance never writes during a live game or recovery. This
        # does not change the imported source or the selectable recordings.
        from .safety import DevelopmentGate,ProtectedOperation
        try:
            with DevelopmentGate(folder,'write validated catalogue cache'):
                if file_stamp(source)!=before:raise ValueError('Catalogue changed before cache write')
                write_cache(cache,source_hash,rules,data,report)
        except (OSError,ValueError,ProtectedOperation):
            logger.warning('startup_catalog_cache_not_written',exc_info=False)
    logger.info('startup_catalog_loaded cache=miss elapsed_seconds=%.3f rows=%s',time.perf_counter()-started,len(data['rows']))
    return data,report
