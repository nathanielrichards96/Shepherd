"""Correlated diagnostic records; no screen storage or game interaction."""
import json,logging,time

def record(stage, trace=None, **details):
    logging.getLogger('zhcoach.pipeline').info('pipeline_trace %s',json.dumps(
        {'stage':stage,'monotonic':time.monotonic(),**(trace or {}),**details},ensure_ascii=False))
