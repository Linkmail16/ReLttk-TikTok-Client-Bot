import json

from conftest import mod

pb, im = mod("core.pb"), mod("core.im")
f_varint, f_str, f_bytes, f_kv = pb.f_varint, pb.f_str, pb.f_bytes, pb.f_kv

PRIVATE, GROUP = "0:1:100:200", "7000000000000000001"
SERVER_ID, INDEX, SHORT = 7643714214541166097, 1796267586000123, 7305620471088775555


def content_type(content):
    if "tips" in content:
        return 1
    return 1031 if (content.get("aweType") or 0) > 103000 else 7


def body(content=None, *, conv=PRIVATE, sender=200, ctype=None, server_id=SERVER_ID, ext=None, tail=b""):
    return (f_str(1, conv) + f_varint(2, 1) + f_varint(3, server_id) + f_varint(4, INDEX) +
            f_varint(5, SHORT) + f_varint(6, content_type(content or {}) if ctype is None else ctype) + f_varint(7, sender) +
            f_str(8, json.dumps(content or {})) +
            b"".join(f_kv(9, k, v) for k, v in {"s:client_message_id": "CID-1", **(ext or {})}.items()) +
            f_varint(10, 1796267586000) + f_str(14, "sec") + tail)


def frame(cmd, inner, status=0, lz4=False):
    payload = f_varint(1, cmd) + f_varint(3, status) + f_str(4, "OK") + f_bytes(6, f_bytes(cmd, inner))
    enc = "pb"
    if lz4:
        import lz4.block
        payload, enc = lz4.block.compress(payload, store_size=False), "__lz4"
    return f_varint(1, 1) + f_varint(4, 1) + f_str(6, enc) + f_bytes(8, payload)


def push(message, badge=5, **kw):
    return frame(500, f_bytes(5, message) + f_bytes(25, f_varint(4, badge)), **kw)
