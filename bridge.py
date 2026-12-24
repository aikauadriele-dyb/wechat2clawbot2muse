#!/usr/bin/env python3
"""Muse <-> WeChat bridge via Tencent iLink Bot protocol (ClawBot).

Clean-room implementation from the official protocol doc:
https://github.com/tencent/openclaw-weixin/blob/HEAD/docs/protocol_zh_CN.md

Commands:
  login        fetch binding QR, save qr.png, poll until confirmed/expired
  daemon       long-poll getUpdates -> inbox/, send outbox/ via sendMessage
  send <text>  send a text message to the owner immediately

Credentials (bot_token etc.) live in credentials.json (chmod 600), never printed.
Only messages from the bound owner (ilink_user_id) are accepted into inbox.
"""
import base64
import json
import os
import random
import sys
import time
import urllib.parse
import urllib.request
import uuid

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(BASE, "vendor"))
CRED_PATH = os.path.join(BASE, "credentials.json")
INBOX = os.path.join(BASE, "inbox")
OUTBOX = os.path.join(BASE, "outbox")
STATE_PATH = os.path.join(BASE, "state.json")
DEFAULT_API = "https://ilinkai.weixin.qq.com"
CHANNEL_VERSION = "3.0.1/muse-bridge-1.0"
CLIENT_VERSION = str(0x00030001)  # 0x00MMNNPP for 3.0.1


def app_headers():
    return {
        "iLink-App-Id": "bot",
        "iLink-App-ClientVersion": CLIENT_VERSION,
    }


def uin_header():
    return base64.b64encode(str(random.getrandbits(32)).encode()).decode()


def post_json(url, body, headers, timeout=40):
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def get_json(url, headers, timeout=40):
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def base_info():
    return {"channel_version": CHANNEL_VERSION, "bot_agent": "Muse"}


def load_cred():
    with open(CRED_PATH) as f:
        return json.load(f)


def auth_headers(cred):
    return {
        **app_headers(),
        "AuthorizationType": "ilink_bot_token",
        "Authorization": f"Bearer {cred['bot_token']}",
        "X-WECHAT-UIN": uin_header(),
    }


def api_base(cred):
    return cred.get("baseurl") or DEFAULT_API


# ---------------- login ----------------

def fetch_qrcode():
    headers = {**app_headers(), "AuthorizationType": "ilink_bot_token",
               "X-WECHAT-UIN": uin_header()}
    return post_json(f"{DEFAULT_API}/ilink/bot/get_bot_qrcode?bot_type=3",
                     {"local_token_list": []}, headers)


def save_qr_image(content):
    """qrcode_img_content may be a URL or raw content to encode."""
    path = os.path.join(BASE, "qr.png")
    if content.startswith("http"):
        req = urllib.request.Request(content, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = resp.read()
        if data[:4] == b"\x89PNG" or data[:3] == b"\xff\xd8\xff":
            with open(path, "wb") as f:
                f.write(data)
            return path
    # encode raw content as QR
    try:
        import qrcode
    except ImportError:
        os.system(f"{sys.executable} -m pip install -q qrcode[pil] >/dev/null 2>&1")
        import qrcode
    qrcode.make(content).save(path)
    return path


def login():
    refresh = 0
    while refresh <= 3:
        qr = fetch_qrcode()
        qrcode_val = qr["qrcode"]
        img = save_qr_image(qr["qrcode_img_content"])
        print(f"QR_READY {img}", flush=True)
        host = DEFAULT_API
        pin = None
        deadline = time.time() + 600
        while time.time() < deadline:
            url = f"{host}/ilink/bot/get_qrcode_status?qrcode={urllib.parse.quote(qrcode_val)}"
            if pin:
                url += f"&verify_code={urllib.parse.quote(pin)}"
            try:
                r = get_json(url, app_headers(), timeout=40)
            except Exception:
                r = {"status": "wait"}
            status = r.get("status", "wait")
            print(f"STATUS {status}", flush=True)
            if status == "confirmed":
                cred = {
                    "bot_token": r["bot_token"],
                    "ilink_bot_id": r.get("ilink_bot_id", ""),
                    "baseurl": r.get("baseurl") or DEFAULT_API,
                    "ilink_user_id": r.get("ilink_user_id", ""),
                    "bound_at": int(time.time()),
                }
                with open(CRED_PATH, "w") as f:
                    json.dump(cred, f)
                os.chmod(CRED_PATH, 0o600)
                print("LOGIN_OK", flush=True)
                return 0
            if status == "scaned_but_redirect" and r.get("redirect_host"):
                host = f"https://{r['redirect_host']}"
            elif "need_verifycode" in status:
                print("NEED_PIN write digits to pin.txt", flush=True)
                pin_path = os.path.join(BASE, "pin.txt")
                pin = None
                for _ in range(120):
                    if os.path.exists(pin_path):
                        pin = open(pin_path).read().strip()
                        os.remove(pin_path)
                        break
                    time.sleep(1)
            elif status == "scaned":
                pin = None
            elif status in ("expired", "verify_code_blocked"):
                break
            elif status == "binded_redirect":
                print("ALREADY_BOUND", flush=True)
                return 2
            time.sleep(1)
        refresh += 1
        print(f"QR_REFRESH {refresh}", flush=True)
    print("LOGIN_FAILED", flush=True)
    return 1


# ---------------- send ----------------

def send_text(text, cred=None, context_token=None, client_id=None):
    cred = cred or load_cred()
    msg = {
        "from_user_id": "",
        "to_user_id": cred["ilink_user_id"],
        "client_id": client_id or uuid.uuid4().hex,
        "message_type": 2,
        "message_state": 2,
        "item_list": [{"type": 1, "text_item": {"text": text}}],
    }
    if context_token:
        msg["context_token"] = context_token
    r = post_json(f"{api_base(cred)}/ilink/bot/sendmessage",
                  {"msg": msg, "base_info": base_info()}, auth_headers(cred))
    if r.get("ret", 0) != 0:
        raise RuntimeError(f"sendMessage ret={r.get('ret')} {r.get('errmsg')}")
    record_history(r.get("message_id"), text)
    mirror("out", text)
    return r


# ---------------- daemon ----------------

def load_state():
    if os.path.exists(STATE_PATH):
        return json.load(open(STATE_PATH))
    return {"get_updates_buf": "", "context_token": ""}


def save_state(s):
    with open(STATE_PATH, "w") as f:
        json.dump(s, f)


HISTORY_PATH = os.path.join(BASE, "history.json")


def record_history(message_id, text):
    if not message_id or not text:
        return
    hist = {}
    if os.path.exists(HISTORY_PATH):
        try:
            hist = json.load(open(HISTORY_PATH))
        except Exception:
            hist = {}
    hist[str(message_id)] = text[:500]
    if len(hist) > 500:
        hist = dict(list(hist.items())[-500:])
    json.dump(hist, open(HISTORY_PATH, "w"), ensure_ascii=False)


def lookup_history(message_id):
    if os.path.exists(HISTORY_PATH):
        try:
            return json.load(open(HISTORY_PATH)).get(str(message_id), "")
        except Exception:
            return ""
    return ""


MIRROR_PATH = os.path.join(BASE, "mirror.jsonl")


def mirror_topic(text):
    head = text[:120]
    if text.startswith("每日简报") or "每日简报" in head:
        return "briefing"
    if text.startswith("道德经") or "道德经" in head or "老子" in head:
        return "daodejing"
    if "未知的已知" in head or "概念卡" in head:
        return "unknown-knowns"
    if text.startswith(("黄金提醒", "【黄金")) or ("挂单" in head and "提醒" in head) or "771" in head and "黄金" in head:
        return "gold"
    return "chat"


def mirror(direction, text):
    """Append-only mirror log for syncing into Muse side chats.

    topic 只是关键词粗猜（hint）；最终归类由同步时按内容语义判定
    （2026-12-24 owner 要求：按内容分类，不按时间/关键词）。
    """
    if text.strip() == "收到，正在处理，稍等一下。":
        return  # 过渡应答不收录（2026-12-24 owner 规则）
    try:
        entry = {"ts": int(time.time()), "dir": direction,
                 "topic": mirror_topic(text), "text": text}
        with open(MIRROR_PATH, "a") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def extract_text(msg):
    parts = []
    for item in msg.get("item_list") or []:
        ref = item.get("ref_msg") or {}
        if ref:
            ref_item = ref.get("message_item") or {}
            ref_text = ((ref_item.get("text_item") or {}).get("text")
                        or ref.get("title")
                        or lookup_history(ref_item.get("msg_id"))
                        or lookup_history(ref.get("svr_id")) or "")
            if ref_text:
                parts.append(f"[引用: {ref_text}]")
        t = item.get("type")
        if t == 1:
            parts.append((item.get("text_item") or {}).get("text", ""))
        elif t == 3:
            vt = (item.get("voice_item") or {}).get("text", "")
            parts.append(f"[语音] {vt}" if vt else "[语音消息]")
        elif t in (2, 4, 5):
            kind = {2: "image", 4: "file", 5: "video"}[t]
            label = {"image": "图片", "file": "文件", "video": "视频"}[kind]
            try:
                path = download_media(item, kind)
            except Exception as e:
                path = None
                print(f"media download failed: {e}", flush=True)
            parts.append(f"[{label}已存到 {path}]" if path else f"[{label}消息，下载失败]")
    return "\n".join(p for p in parts if p)


def _is_pre_delivery_error(e):
    """True when the request provably never reached the server
    (DNS / connect / TLS handshake / proxy connect), so retrying
    cannot duplicate a delivered message."""
    import socket
    import ssl
    reason = getattr(e, "reason", e)
    if isinstance(reason, (socket.gaierror, ConnectionRefusedError,
                           ssl.SSLError)):
        return True
    s = str(e)
    return any(k in s for k in (
        "WRONG_VERSION_NUMBER", "Name or service not known",
        "Temporary failure in name resolution", "Connection refused",
        "407 Proxy", "Tunnel connection failed", "CERTIFICATE_VERIFY"))


def daemon():
    import fcntl
    import hashlib
    import signal
    import threading
    signal.signal(signal.SIGHUP, signal.SIG_IGN)

    # single instance: keeper fallback + systemd must not race getUpdates
    lock_f = open(os.path.join(BASE, "daemon.lock"), "w")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("DAEMON_ALREADY_RUNNING, exiting", flush=True)
        return

    def heartbeat_loop():
        while True:
            with open(os.path.join(BASE, "heartbeat"), "w") as f:
                f.write(str(int(time.time())))
            time.sleep(10)
    threading.Thread(target=heartbeat_loop, daemon=True).start()
    os.makedirs(INBOX, exist_ok=True)
    os.makedirs(OUTBOX, exist_ok=True)
    with open(os.path.join(BASE, "daemon.pid"), "w") as f:
        f.write(str(os.getpid()))
    cred = load_cred()
    state = load_state()
    state_lock = threading.Lock()
    shared = {"pending_ack_at": None, "last_send_at": 0,
              "session_paused_until": 0}

    def ctx_token():
        with state_lock:
            return state.get("context_token") or None

    def outbox_loop():
        retry_at = {}
        while True:
            time.sleep(1)
            # delayed ack: no reply within 10s of the owner's message -> say so
            pa = shared["pending_ack_at"]
            if pa and time.time() >= pa:
                if shared["last_send_at"] < pa - 10:
                    try:
                        send_text("收到，正在处理，稍等一下。", cred,
                                  ctx_token())
                        shared["last_send_at"] = time.time()
                    except Exception as e:
                        print(f"ack failed: {e}", flush=True)
                shared["pending_ack_at"] = None
            if time.time() < shared["session_paused_until"]:
                continue
            for name in sorted(os.listdir(OUTBOX)):
                if not name.endswith(".json"):
                    continue
                if time.time() < retry_at.get(name, 0):
                    continue
                p = os.path.join(OUTBOX, name)
                claimed = p + ".sending"
                try:
                    os.rename(p, claimed)  # atomic claim
                except FileNotFoundError:
                    continue
                try:
                    payload = json.load(open(claimed))
                    ctx = ctx_token()
                    # dedupe: identical text within 10 min dropped
                    # unless tagged duplicate-send
                    sent_log_path = os.path.join(BASE, "sent_log.json")
                    sent_log = {}
                    if os.path.exists(sent_log_path):
                        try:
                            sent_log = json.load(open(sent_log_path))
                        except Exception:
                            sent_log = {}
                    text = payload.get("text") or ""
                    if text and not text.startswith("【重复发送】"):
                        h = hashlib.md5(text.encode()).hexdigest()
                        if time.time() - sent_log.get(h, 0) < 600:
                            print(f"DEDUPED {name}", flush=True)
                            payload.pop("text", None)
                            text = ""
                        else:
                            sent_log[h] = time.time()
                            sent_log = {k: v for k, v in sent_log.items()
                                        if time.time() - v < 3600}
                            json.dump(sent_log, open(sent_log_path, "w"))
                    # deterministic client_id: a retry reuses the same id
                    cid = hashlib.md5(name.encode()).hexdigest()
                    for kind in ("image", "video", "file"):
                        if payload.get(kind):
                            send_media(payload[kind], kind, cred, ctx,
                                       client_id=cid + kind)
                            payload.pop(kind)
                            json.dump(payload, open(claimed, "w"),
                                      ensure_ascii=False)
                    if text:
                        send_text(text, cred, ctx, client_id=cid)
                    os.remove(claimed)
                    retry_at.pop(name, None)
                    shared["last_send_at"] = time.time()
                    print(f"SENT {name}", flush=True)
                except Exception as e:
                    if _is_pre_delivery_error(e):
                        # never reached server: keep and retry, no dup risk
                        try:
                            os.rename(claimed, p)
                        except FileNotFoundError:
                            pass
                        retry_at[name] = time.time() + 15
                        print(f"outbox send deferred {name}: {e} "
                              f"(pre-delivery, will retry)", flush=True)
                    else:
                        # ambiguous: may have delivered. owner rule:
                        # never duplicate -> drop rather than retry.
                        print(f"outbox send failed {name}: {e} "
                              f"(dropped, no retry)", flush=True)
                        try:
                            os.remove(claimed)
                        except FileNotFoundError:
                            pass
    threading.Thread(target=outbox_loop, daemon=True).start()

    try:
        post_json(f"{api_base(cred)}/ilink/bot/msg/notifystart",
                  {"base_info": base_info()}, auth_headers(cred), timeout=15)
    except Exception as e:
        print(f"notifyStart failed: {e}", flush=True)
    print("DAEMON_STARTED", flush=True)
    backoff = 1
    poll_timeout_ms = 35000  # official client value; server may adjust
    while True:
        with state_lock:
            buf = state.get("get_updates_buf", "")
        try:
            r = post_json(
                f"{api_base(cred)}/ilink/bot/getupdates",
                {"get_updates_buf": buf, "base_info": base_info()},
                auth_headers(cred), timeout=poll_timeout_ms / 1000 + 5)
        except Exception as e:
            if "timed out" in str(e).lower():
                # our own long-poll timeout = empty round, not a failure
                continue
            print(f"getUpdates error: {e}", flush=True)
            time.sleep(backoff)
            backoff = min(backoff * 2, 30)
            continue
        backoff = 1
        if r.get("longpolling_timeout_ms"):
            poll_timeout_ms = int(r["longpolling_timeout_ms"])
        ret = r.get("ret", 0)
        errcode = r.get("errcode", 0)
        if ret == -14 or errcode == -14:
            print("SESSION_PAUSED 1h (ret -14)", flush=True)
            shared["session_paused_until"] = time.time() + 3600
            time.sleep(3600)
            continue
        if ret != 0:
            print(f"getUpdates ret={ret} {r.get('errmsg')}", flush=True)
            time.sleep(5)
            continue
        # proof of real connectivity for the keeper (heartbeat only
        # proves the process is alive, not that the network works)
        with open(os.path.join(BASE, "last_ok"), "w") as f:
            f.write(str(int(time.time())))
        with state_lock:
            if r.get("get_updates_buf"):
                state["get_updates_buf"] = r["get_updates_buf"]
            save_state(state)
        for msg in r.get("msgs") or []:
            if msg.get("message_type") != 1:
                continue
            if msg.get("from_user_id") != cred["ilink_user_id"]:
                print("IGNORED non-owner message", flush=True)
                continue
            if msg.get("context_token"):
                with state_lock:
                    state["context_token"] = msg["context_token"]
                    save_state(state)
            threading.Thread(
                target=send_typing,
                args=(cred, ctx_token()),
                kwargs={"status": 1}, daemon=True).start()
            raw_dir = os.path.join(BASE, "raw")
            os.makedirs(raw_dir, exist_ok=True)
            with open(os.path.join(raw_dir,
                                   f"{msg.get('message_id','x')}.json"),
                      "w") as f:
                json.dump(msg, f, ensure_ascii=False)
            text = extract_text(msg)
            record_history(msg.get("message_id"), text)
            mirror("in", text)
            if not text:
                continue
            fname = f"{int(time.time()*1000)}-{msg.get('message_id','x')}.json"
            with open(os.path.join(INBOX, fname), "w") as f:
                json.dump({"text": text,
                           "create_time_ms": msg.get("create_time_ms"),
                           "message_id": msg.get("message_id")},
                          f, ensure_ascii=False)
            shared["pending_ack_at"] = time.time() + 10
            print(f"INBOX {fname}: {text[:60]}", flush=True)


# ---------------- media (CDN AES-128-ECB) ----------------
import hashlib
import mimetypes

CDN_BASE = "https://novac2c.cdn.weixin.qq.com/c2c"
MEDIA_DIR = os.path.join(BASE, "media")


def _aes_ecb_encrypt(key, data):
    from Crypto.Cipher import AES
    pad = 16 - (len(data) % 16)
    return AES.new(key, AES.MODE_ECB).encrypt(data + bytes([pad]) * pad)


def _aes_ecb_decrypt(key, data):
    from Crypto.Cipher import AES
    out = AES.new(key, AES.MODE_ECB).decrypt(data)
    pad = out[-1]
    return out[:-pad] if 0 < pad <= 16 else out


def upload_media(path, media_type, cred):
    """media_type: 1 image, 2 video, 3 file. Returns CDNMedia dict."""
    raw = open(path, "rb").read()
    key = os.urandom(16)
    cipher = _aes_ecb_encrypt(key, raw)
    filekey = uuid.uuid4().hex
    r = post_json(f"{api_base(cred)}/ilink/bot/getuploadurl", {
        "filekey": filekey,
        "media_type": media_type,
        "to_user_id": cred["ilink_user_id"],
        "rawsize": len(raw),
        "rawfilemd5": hashlib.md5(raw).hexdigest(),
        "filesize": len(cipher),
        "no_need_thumb": True,
        "aeskey": key.hex(),
        "base_info": base_info(),
    }, auth_headers(cred))
    url = r.get("upload_full_url") or (
        f"{CDN_BASE}/upload?encrypted_query_param="
        f"{urllib.parse.quote(r['upload_param'])}&filekey={filekey}")
    last_err = None
    for _ in range(3):
        req = urllib.request.Request(url, data=cipher, method="POST",
                                     headers={"Content-Type": "application/octet-stream"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                enc_param = resp.headers.get("x-encrypted-param")
                if resp.status == 200 and enc_param:
                    return {"encrypt_query_param": enc_param,
                            "aes_key": base64.b64encode(key.hex().encode()).decode(),
                            "encrypt_type": 1}
                last_err = f"status={resp.status} param={bool(enc_param)}"
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:
                raise RuntimeError(f"CDN upload HTTP {e.code}")
            last_err = str(e)
        except Exception as e:
            last_err = str(e)
    raise RuntimeError(f"CDN upload failed: {last_err}")


def send_media(path, kind, cred=None, context_token=None, client_id=None):
    """kind: image|video|file"""
    cred = cred or load_cred()
    media_type = {"image": 1, "video": 2, "file": 3}[kind]
    media = upload_media(path, media_type, cred)
    size = os.path.getsize(path)
    if kind == "image":
        item = {"type": 2, "image_item": {"media": media, "mid_size": size}}
    elif kind == "video":
        item = {"type": 5, "video_item": {"media": media, "video_size": size}}
    else:
        item = {"type": 4, "file_item": {"media": media,
                                          "file_name": os.path.basename(path),
                                          "len": str(size)}}
    msg = {"from_user_id": "", "to_user_id": cred["ilink_user_id"],
           "client_id": client_id or uuid.uuid4().hex, "message_type": 2,
           "message_state": 2, "item_list": [item]}
    if context_token:
        msg["context_token"] = context_token
    r = post_json(f"{api_base(cred)}/ilink/bot/sendmessage",
                  {"msg": msg, "base_info": base_info()}, auth_headers(cred))
    if r.get("ret", 0) != 0:
        raise RuntimeError(f"sendMessage(media) ret={r.get('ret')} {r.get('errmsg')}")
    return r


def download_media(item, kind):
    """Download+decrypt inbound media; returns local path or None."""
    sub = item.get(f"{kind}_item") or {}
    media = sub.get("media") or {}
    url = media.get("full_url")
    if not url and media.get("encrypt_query_param"):
        url = (f"{CDN_BASE}/download?encrypted_query_param="
               f"{urllib.parse.quote(media['encrypt_query_param'])}")
    if not url:
        return None
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    data = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = resp.read()
            break
        except Exception:
            if attempt == 2:
                import subprocess
                data = subprocess.check_output(
                    ["curl", "-sL", "--max-time", "60", url])
    key = None
    if kind == "image" and sub.get("aeskey"):
        key = bytes.fromhex(sub["aeskey"])
    elif media.get("aes_key"):
        decoded = base64.b64decode(media["aes_key"])
        key = bytes.fromhex(decoded.decode()) if len(decoded) == 32 else decoded
    if key:
        data = _aes_ecb_decrypt(key, data)
    os.makedirs(MEDIA_DIR, exist_ok=True)
    ext = {"image": ".jpg", "video": ".mp4", "voice": ".silk"}.get(kind, "")
    name = sub.get("file_name") or f"{int(time.time()*1000)}{ext}"
    path = os.path.join(MEDIA_DIR, name)
    with open(path, "wb") as f:
        f.write(data)
    return path


def send_typing(cred, context_token=None, status=1):
    try:
        cfg = post_json(f"{api_base(cred)}/ilink/bot/getconfig",
                        {"ilink_user_id": cred["ilink_user_id"],
                         **({"context_token": context_token} if context_token else {}),
                         "base_info": base_info()}, auth_headers(cred), timeout=15)
        ticket = cfg.get("typing_ticket")
        if not ticket:
            return
        post_json(f"{api_base(cred)}/ilink/bot/sendtyping",
                  {"ilink_user_id": cred["ilink_user_id"], "typing_ticket": ticket,
                   "status": status, "base_info": base_info()},
                  auth_headers(cred), timeout=15)
    except Exception as e:
        print(f"typing failed: {e}", flush=True)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "login":
        sys.exit(login())
    elif cmd == "daemon":
        daemon()
    elif cmd == "send":
        send_text(sys.argv[2])
        print("SENT_OK")
    else:
        print(__doc__)
        sys.exit(2)

