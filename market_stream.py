"""Validate Deribit's chain-wide timestamped mark-IV stream against REST.

This is independent evidence, not an assertion that forwards or OI are fresh.
"""
import json
import math
import time
from datetime import datetime, timezone

import websocket


class StreamError(ValueError):
    pass


def collect_marks(asset, *, timeout=20, expected_names=None, connector=websocket.create_connection):
    if asset not in ('BTC', 'ETH') or timeout <= 0:
        raise ValueError('invalid stream request')
    channel = f'markprice.options.{asset.lower()}_usd'
    try:
        connection = connector('wss://www.deribit.com/ws/api/v2', timeout=timeout)
    except (websocket.WebSocketException, OSError, TimeoutError) as exc:
        raise StreamError('mark stream connection failed') from exc
    try:
        connection.send(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'public/subscribe',
                                    'params': {'channels': [channel]}}))
        deadline = time.monotonic() + timeout
        acknowledged = False
        latest = {}
        expected = set(expected_names or ())
        # Frames may precede subscription acknowledgement or arrive in several
        # batches. Merge updates by event timestamp; do not mistake the first
        # notification for the entire initial universe.
        while time.monotonic() < deadline:
            connection.settimeout(max(.1, deadline - time.monotonic()))
            try:
                msg = json.loads(connection.recv())
            except websocket.WebSocketTimeoutException:
                break
            if msg.get('id') == 1:
                if msg.get('error') or channel not in msg.get('result', []):
                    raise StreamError('subscription rejected')
                acknowledged = True
            params = msg.get('params') or {}
            if params.get('channel') == channel:
                data = params.get('data')
                if not isinstance(data, list):
                    raise StreamError('invalid mark payload')
                for event in data:
                    if not isinstance(event, dict) or not isinstance(event.get('instrument_name'), str):
                        raise StreamError('invalid mark event')
                    name = event['instrument_name']
                    timestamp = event.get('timestamp')
                    if not isinstance(timestamp, (int, float)) or not math.isfinite(timestamp):
                        raise StreamError('invalid mark timestamp')
                    if name in latest and timestamp == latest[name]['timestamp'] and event != latest[name]:
                        raise StreamError('conflicting mark events at same timestamp')
                    if name not in latest or timestamp > latest[name]['timestamp']:
                        latest[name] = event
            if acknowledged and latest and (not expected or expected.issubset(latest)):
                return list(latest.values()), datetime.now(timezone.utc)
        if acknowledged and latest:
            return list(latest.values()), datetime.now(timezone.utc)
        raise StreamError('initial snapshot timeout')
    except (websocket.WebSocketException, TimeoutError, json.JSONDecodeError) as exc:
        raise StreamError('mark stream unavailable') from exc
    finally:
        connection.close()


def compare_marks(snapshot, marks, received_at, max_age_seconds=90, iv_tolerance_pp=.011):
    """Strictly compare each positive-OI REST ledger row to one stream event.

    IV stream units are decimal and REST mark_iv is percent. `timestamp` is
    the exchange's mark event time; this is not an OI or forward timestamp.
    Never mark an incomplete comparison as valid.
    """
    if received_at.tzinfo is None or max_age_seconds <= 0 or iv_tolerance_pp < 0:
        raise ValueError('invalid comparison parameters')
    ledger = snapshot.get('instrument_ledger') or []
    if not ledger:
        raise StreamError('empty REST ledger')
    by_name = {}
    for event in marks:
        if not isinstance(event, dict) or not isinstance(event.get('instrument_name'), str):
            raise StreamError('invalid stream event')
        name = event['instrument_name']
        if name in by_name:
            raise StreamError('duplicate mark event')
        by_name[name] = event
    counts = {'expected': len(ledger), 'matched': 0, 'missing': 0, 'invalid': 0,
              'stale_or_future': 0, 'iv_mismatch': 0}
    ages, differences, mismatches, missing_names = [], [], [], []
    seen = set()
    for item in ledger:
        name = item['instrument']
        if name in seen:
            raise StreamError('duplicate REST ledger row')
        seen.add(name)
        mark = by_name.get(name)
        if mark is None:
            counts['missing'] += 1
            if len(missing_names) < 8:
                missing_names.append(name)
            continue
        try:
            timestamp, iv, expected = float(mark['timestamp']), float(mark['iv']), float(item['mark_iv_percent'])
            if not all(math.isfinite(v) and v > 0 for v in (timestamp, iv, expected)):
                raise ValueError()
            age = received_at.timestamp() - timestamp / 1000
            diff = abs(iv * 100 - expected)
        except (ValueError, KeyError, TypeError, OverflowError):
            counts['invalid'] += 1
            continue
        ages.append(age)
        differences.append(diff)
        if not -5 <= age <= max_age_seconds:
            counts['stale_or_future'] += 1
        elif diff > iv_tolerance_pp:
            counts['iv_mismatch'] += 1
            if len(mismatches) < 12:
                mismatches.append({'instrument': name, 'stream_iv_decimal': iv, 'rest_iv_percent': expected, 'difference_pp': diff})
        else:
            counts['matched'] += 1
    return {'counts': counts, 'complete_and_consistent': counts['matched'] == counts['expected'],
            'mismatch_examples': mismatches, 'missing_examples': missing_names,
            'min_event_age_seconds': min(ages) if ages else None,
            'max_event_age_seconds': max(ages) if ages else None,
            'max_iv_difference_percentage_points': max(differences) if differences else None,
            'iv_tolerance_percentage_points': iv_tolerance_pp,
            'received_at': received_at.isoformat(),
            'limitations': ['mark event time is not a forward or OI observation timestamp',
                            'REST and WebSocket inputs are asynchronous',
                            'consistency check does not validate the model or dealer positioning']}
