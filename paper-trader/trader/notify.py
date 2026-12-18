import os, sys, urllib.request


def send(msg, topic=None, server=None, token=None):
    """POST one notification to ntfy. msg = dict(title, body, priority, tags). Returns True on success."""
    topic = topic or os.environ.get('NTFY_TOPIC')
    if not topic:
        print(f"[ntfy disabled] {msg['title']}\n{msg['body']}\n")
        return True
    server = (server or os.environ.get('NTFY_SERVER') or 'https://ntfy.sh').rstrip('/')
    token = token or os.environ.get('NTFY_TOKEN')
    h = {'Title': msg['title'].encode('ascii', 'ignore').decode(), 'Priority': str(msg.get('priority', 3)),
         'Tags': msg.get('tags', ''), 'User-Agent': 'paper-trader/1.0'}
    if token:
        h['Authorization'] = 'Bearer ' + token
    try:
        req = urllib.request.Request(f'{server}/{topic}', data=msg['body'].encode('utf-8'), headers=h, method='POST')
        urllib.request.urlopen(req, timeout=20).read()
        return True
    except Exception as e:
        print(f'[ntfy] send failed: {e}', file=sys.stderr)
        return False


def flush(state):
    """Send queued messages in order; keep the ones that failed (max 60) for the next run."""
    keep = []
    for m in state['outbox']:
        if keep or not send(m):          # preserve order: once one fails, keep the rest
            keep.append(m)
    state['outbox'] = keep[-60:]
