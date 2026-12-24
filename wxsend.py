#!/usr/bin/env python3
"""Queue a WeChat message via the bridge outbox. Usage: wxsend.py <text>  (or stdin)"""
import json
import os
import sys
import time

text = sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read()
outbox = os.path.expanduser("~/workspace/wechat-bridge/outbox")
os.makedirs(outbox, exist_ok=True)
name = f"{int(time.time()*1000)}.json"
with open(os.path.join(outbox, name), "w") as f:
    json.dump({"text": text}, f, ensure_ascii=False)
print(f"queued {name}")
