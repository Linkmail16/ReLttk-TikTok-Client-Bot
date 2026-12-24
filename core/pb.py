import struct


def varint(v: int) -> bytes:
    v = int(v)
    if v < 0:
        raise ValueError(f"negative number: {v}")
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        out.append(b | 0x80 if v else b)
        if not v:
            return bytes(out)


def f_varint(field: int, v: int) -> bytes:
    return varint(field << 3) + varint(v)


def f_bytes(field: int, v: bytes) -> bytes:
    return varint((field << 3) | 2) + varint(len(v)) + v


def f_str(field: int, s: str) -> bytes:
    return f_bytes(field, s.encode())


def f_double(field: int, v: float) -> bytes:
    return varint((field << 3) | 1) + struct.pack("<d", v)


def f_kv(field: int, k: str, v: str) -> bytes:
    return f_bytes(field, f_str(1, k) + f_str(2, v))


def read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    v = shift = 0
    while pos < len(buf) and shift < 70:
        b = buf[pos]
        pos += 1
        v |= (b & 0x7F) << shift
        if not b & 0x80:
            return v, pos
        shift += 7
    raise ValueError("truncated varint")


class Message:
    def __init__(self, buf: bytes = b""):
        self.fields: list[tuple[int, int | bytes]] = []
        pos = 0
        while pos < len(buf):
            tag, pos = read_varint(buf, pos)
            num, wire = tag >> 3, tag & 7
            if num == 0:
                raise ValueError("invalid field number")
            if wire == 0:
                value, pos = read_varint(buf, pos)
            elif wire == 2:
                size, pos = read_varint(buf, pos)
                if pos + size > len(buf):
                    raise ValueError("truncated field")
                value = buf[pos:pos + size]
                pos += size
            elif wire in (1, 5):
                pos += 8 if wire == 1 else 4
                if pos > len(buf):
                    raise ValueError("truncated field")
                continue
            else:
                raise ValueError(f"unsupported wire type {wire}")
            self.fields.append((num, value))

    def __bool__(self):
        return bool(self.fields)

    def int(self, num: int, default: int = 0) -> int:
        return next((v for n, v in self.fields if n == num and not isinstance(v, bytes)), default)

    def bytes(self, num: int) -> bytes:
        return next((v for n, v in self.fields if n == num and isinstance(v, bytes)), b"")

    def str(self, num: int) -> str:
        return self.bytes(num).decode("utf-8", "replace")

    def all(self, num: int) -> list:
        return [v for n, v in self.fields if n == num and isinstance(v, bytes)]

    def ints(self, num: int) -> list:
        return [v for n, v in self.fields if n == num and not isinstance(v, bytes)]

    def msg(self, *path: int) -> "Message":
        cur = self
        for num in path:
            cur = parse(cur.bytes(num))
        return cur

    def kv(self, num: int) -> dict:
        out = {}
        for blob in self.all(num):
            m = parse(blob)
            if m.str(1):
                out[m.str(1)] = m.str(2)
        return out


def parse(buf: bytes) -> Message:
    try:
        return Message(buf)
    except ValueError:
        return Message()
