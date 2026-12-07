"""Persistent JSON logs, including failures hidden by pythonw."""
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys
import threading
import traceback
import faulthandler
from datetime import datetime, timezone


class JsonFormatter(logging.Formatter):
    def format(self, record):
        value = {'time':datetime.now(timezone.utc).isoformat(), 'level':record.levelname,
                 'component':record.name, 'event':record.getMessage()}
        if record.exc_info:
            value['traceback'] = self.formatException(record.exc_info)
        return json.dumps(value,ensure_ascii=False)


def configure(folder):
    folder = Path(folder)/'logs'
    folder.mkdir(parents=True,exist_ok=True)
    global fatal_stream
    fatal_stream=open(folder/'native-crashes.log','a',encoding='utf-8')
    faulthandler.enable(file=fatal_stream)
    logger = logging.getLogger('zhcoach')
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = RotatingFileHandler(folder/'application.jsonl',maxBytes=2_000_000,backupCount=4,encoding='utf-8')
        handler.setFormatter(JsonFormatter());logger.addHandler(handler)
        if sys.stderr:
            logger.addHandler(logging.StreamHandler(sys.stderr))
    def unhandled(kind,error,tb):
        logger.critical('unhandled_exception',exc_info=(kind,error,tb))
    sys.excepthook = unhandled
    threading.excepthook = lambda args: unhandled(args.exc_type,args.exc_value,args.exc_traceback)
    logger.info('startup python=%s executable=%s folder=%s',sys.version.split()[0],sys.executable,folder.parent)
    import hashlib
    package=folder.parent/'src/zhcoach'
    logger.info('loaded_source_fingerprints %s',json.dumps({name:hashlib.sha256((package/name).read_bytes()).hexdigest()
        for name in sorted(p.name for p in package.glob('*.py'))}))
    import importlib.util
    missing=[name for name in ('tkinter','PIL','win32com','winrt','rapidocr','onnxruntime') if importlib.util.find_spec(name) is None]
    logger.info('dependency_check missing=%s',missing)
    if missing:logger.warning('optional_features_unavailable %s',missing)
    return logger


def tk_handler(root, notice):
    def report(kind,error,tb):
        logging.getLogger('zhcoach.gui').error('callback_failed',exc_info=(kind,error,tb))
        notice.set(f'Application error: {error}. Details saved in logs/application.jsonl.')
    root.report_callback_exception = report
