"""Decode Moji business data carried in MCP text or structured responses."""
import json


def decode_moji_payload(value):
    for _ in range(8):
        if isinstance(value, str):
            try:
                value, _ = json.JSONDecoder().raw_decode(value.lstrip())
            except (ValueError, TypeError):
                return None
        if isinstance(value, list):
            texts = [item.get('text') for item in value
                     if isinstance(item, dict) and item.get('type') == 'text']
            if not texts:
                return value
            value = texts[0]
            continue
        if not isinstance(value, dict) or value.get('isError') is True:
            return None
        code = value.get('code')
        rc = value.get('rc')
        rc_code = rc.get('c') if isinstance(rc, dict) else None
        if ((code is not None and str(code) not in ('0', '200'))
                or (rc_code is not None and str(rc_code) != '0')):
            return None
        wrapped = value.get('result') or value.get('content') or value.get('data')
        if isinstance(wrapped, (dict, list, str)):
            value = wrapped
            continue
        return value
    return None
