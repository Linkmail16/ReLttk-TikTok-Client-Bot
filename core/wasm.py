import math
import struct

_PAGE = 65536
_END, _ELSE = 0x0B, 0x05
_BLOCK, _LOOP, _IF = 0x02, 0x03, 0x04
_MASK = {32: "0xFFFFFFFF", 64: "0xFFFFFFFFFFFFFFFF"}
_SIGN = {32: "0x80000000", 64: "0x8000000000000000"}

_LOADS = {
    0x28: ("<I", 0), 0x29: ("<Q", 0), 0x2B: ("<d", 0), 0x2C: ("<b", 32), 0x2D: ("<B", 0), 0x2E: ("<h", 32),
    0x2F: ("<H", 0), 0x30: ("<b", 64), 0x31: ("<B", 0), 0x32: ("<h", 64), 0x33: ("<H", 0), 0x34: ("<i", 64), 0x35: ("<I", 0),
}
_STORES = {
    0x36: ("<I", 0), 0x37: ("<Q", 0), 0x39: ("<d", 0), 0x3A: ("<B", 0xFF), 0x3B: ("<H", 0xFFFF),
    0x3C: ("<B", 0xFF), 0x3D: ("<H", 0xFFFF), 0x3E: ("<I", 0xFFFFFFFF),
}
_COMPARE = ("==", "!=", "<s", "<", ">s", ">", "<=s", "<=", ">=s", ">=")
_ARITHMETIC = ("+", "-", "*", "/s", "/", "%s", "%", "&", "|", "^", "<<", ">>s", ">>", "rotl", "rotr")


class Trap(Exception):
    pass


class _Reader:
    def __init__(self, data: bytes, pos: int = 0):
        self.data, self.pos = data, pos

    def byte(self) -> int:
        self.pos += 1
        return self.data[self.pos - 1]

    def take(self, n: int) -> bytes:
        self.pos += n
        return self.data[self.pos - n:self.pos]

    def uint(self) -> int:
        value = shift = 0
        while True:
            b = self.byte()
            value |= (b & 0x7F) << shift
            shift += 7
            if b < 0x80:
                return value

    def sint(self) -> int:
        value = shift = 0
        while True:
            b = self.byte()
            value |= (b & 0x7F) << shift
            shift += 7
            if b < 0x80:
                return value - (1 << shift) if b & 0x40 else value

    def constant(self) -> int:
        op = self.byte()
        if op not in (0x41, 0x42):
            raise NotImplementedError(f"constant 0x{op:02x}")
        value = self.sint() & (0xFFFFFFFF if op == 0x41 else 0xFFFFFFFFFFFFFFFF)
        self.byte()
        return value


def _body(r: _Reader) -> tuple[list, int]:
    out = []
    while True:
        op = r.byte()
        if op in (_END, _ELSE):
            return out, op
        if op in (_BLOCK, _LOOP, _IF):
            if r.byte() != 0x40:
                raise NotImplementedError("blocks with a result")
            first, last = _body(r)
            out.append((op, first, _body(r)[0] if last == _ELSE else []))
        elif op == 0x0E:
            out.append((op, [r.uint() for _ in range(r.uint() + 1)]))
        elif op in (0x0C, 0x0D, 0x10, 0x20, 0x21, 0x22, 0x23, 0x24, 0x3F, 0x40):
            out.append((op, r.uint()))
        elif op == 0x11:
            out.append((op, r.uint(), r.uint()))
        elif 0x28 <= op <= 0x3E:
            r.uint()
            out.append((op, r.uint()))
        elif op in (0x41, 0x42):
            out.append((op, r.sint() & (0xFFFFFFFF if op == 0x41 else 0xFFFFFFFFFFFFFFFF)))
        elif op == 0x44:
            out.append((op, struct.unpack("<d", r.take(8))[0]))
        elif op == 0xFC:
            sub = r.uint()
            for _ in range({10: 2, 11: 1}.get(sub, 0)):
                r.uint()
            out.append((op, sub))
        else:
            out.append((op,))


def _targeted(body: list, depth: int = 0) -> bool:
    for node in body:
        op = node[0]
        if op in (_BLOCK, _LOOP, _IF):
            if _targeted(node[1], depth + 1) or _targeted(node[2], depth + 1):
                return True
        elif op in (0x0C, 0x0D) and node[1] == depth or op == 0x0E and depth in node[1]:
            return True
    return False


class _Writer:
    def __init__(self, module, params: int, results: int):
        self.module, self.results = module, results
        self.lines, self.stack, self.labels = [], [], []
        self.temps, self.params = 0, params

    def line(self, indent: int, text: str):
        self.lines.append(" " * indent + text)

    def keep(self, indent: int, value: str):
        self.temps += 1
        name = f"t{self.temps}"
        self.line(indent, f"{name} = {value}")
        self.stack.append(name)

    def push(self, indent: int, value: str):
        if len(value) > 160:
            self.keep(indent, value)
        else:
            self.stack.append(value)

    def settle(self, indent: int, local: str = ""):
        for i, value in enumerate(self.stack):
            simple = value.isdigit() or value.isidentifier() and value[0] == "t"
            if not simple and (not local or local in value.replace("(", " ").replace(")", " ").split()):
                self.temps += 1
                self.line(indent, f"t{self.temps} = {value}")
                self.stack[i] = f"t{self.temps}"

    def branch(self, indent: int, depth: int):
        if depth == len(self.labels):
            self.line(indent, f"return {self.stack[-1]}" if self.results else "return")
            return
        target = self.labels[-1 - depth]
        away = sum(1 for label in self.labels[len(self.labels) - depth:] if label["looped"])
        if away:
            self.line(indent, f"b = {away}")
            for label in self.labels[len(self.labels) - depth:]:
                label["leaves"] = True
        self.line(indent, "continue" if not away and target["loop"] else "break")

    def nested(self, indent: int, node: tuple):
        op, first, second = node
        condition = self.stack.pop() if op == _IF else ""
        self.settle(indent)
        looped = op == _LOOP or _targeted(first) or _targeted(second)
        looped = looped and not (op == _LOOP and not _targeted(first))
        label = {"loop": op == _LOOP, "looped": looped, "leaves": False}
        self.labels.append(label)
        inner = indent
        if looped:
            self.line(indent, "while 1:")
            inner += 1
        height = len(self.stack)
        if op == _IF:
            self.line(inner, f"if {condition}:")
            self.block(inner + 1, first)
            del self.stack[height:]
            if second:
                self.line(inner, "else:")
                self.block(inner + 1, second)
                del self.stack[height:]
        else:
            self.block(inner, first)
            del self.stack[height:]
        if looped:
            self.line(inner, "break")
        self.labels.pop()
        if looped and label["leaves"]:
            parent = next((x for x in reversed(self.labels) if x["looped"]), None)
            self.line(indent, "if b:")
            self.line(indent + 1, "b -= 1")
            if parent and parent["loop"]:
                self.line(indent + 1, "if b: break")
                self.line(indent + 1, "continue")
            else:
                self.line(indent + 1, "break")

    def block(self, indent: int, body: list):
        start = len(self.lines)
        for node in body:
            if self.step(indent, node):
                break
        if len(self.lines) == start:
            self.line(indent, "pass")

    def call(self, indent: int, target: str, kind: tuple[int, int]):
        params, results = kind
        args = [self.stack.pop() for _ in range(params)][::-1]
        self.settle(indent)
        if results:
            self.keep(indent, f"{target}({', '.join(args)})")
        else:
            self.line(indent, f"{target}({', '.join(args)})")

    def step(self, indent: int, node: tuple) -> bool:
        op, stack = node[0], self.stack
        if op in (_BLOCK, _LOOP, _IF):
            self.nested(indent, node)
        elif op == 0x00:
            self.line(indent, "raise Trap('unreachable')")
            return True
        elif op == 0x01:
            pass
        elif op == 0x0C:
            self.branch(indent, node[1])
            return True
        elif op == 0x0D:
            condition = stack.pop()
            self.settle(indent)
            self.line(indent, f"if {condition}:")
            self.branch(indent + 1, node[1])
        elif op == 0x0E:
            index = stack.pop()
            self.settle(indent)
            self.keep(indent, index)
            index = stack.pop()
            *targets, default = node[1]
            word = "if"
            for target in dict.fromkeys(targets):
                if target != default:
                    cases = [str(i) for i, t in enumerate(targets) if t == target]
                    self.line(indent, f"{word} {index} in ({', '.join(cases)},):")
                    self.branch(indent + 1, target)
                    word = "elif"
            self.branch(indent, default)
            return True
        elif op == 0x0F:
            self.branch(indent, len(self.labels))
            return True
        elif op == 0x10:
            self.call(indent, f"f{node[1]}", self.module.kind_of(node[1]))
        elif op == 0x11:
            index = stack.pop()
            self.call(indent, f"T[{index}]", self.module.types[node[1]])
        elif op == 0x1A:
            stack.pop()
        elif op == 0x1B:
            condition, second, first = stack.pop(), stack.pop(), stack.pop()
            self.push(indent, f"({first} if {condition} else {second})")
        elif op == 0x20:
            stack.append(f"v{node[1]}")
        elif op in (0x21, 0x22):
            name, value = f"v{node[1]}", stack.pop()
            self.settle(indent, name)
            self.line(indent, f"{name} = {value}")
            if op == 0x22:
                stack.append(name)
        elif op == 0x23:
            self.keep(indent, f"G[{node[1]}]")
        elif op == 0x24:
            self.line(indent, f"G[{node[1]}] = {stack.pop()}")
        elif op in _LOADS:
            code, signed = _LOADS[op]
            value = f"L{ord(code[1])}(M, {stack.pop()} + {node[1]})[0]"
            self.keep(indent, f"{value} & {_MASK[signed]}" if signed else value)
        elif op in _STORES:
            code, mask = _STORES[op]
            value, at = stack.pop(), stack.pop()
            self.line(indent, f"S{ord(code[1])}(M, {at} + {node[1]}, {f'{value} & {mask}' if mask else value})")
        elif op == 0x3F:
            self.keep(indent, f"len(M) // {_PAGE}")
        elif op == 0x40:
            self.keep(indent, f"grow({stack.pop()})")
        elif op in (0x41, 0x42):
            stack.append(str(node[1]))
        elif op == 0x44:
            stack.append(f"({node[1]!r})")
        elif op == 0xFC:
            self.extra(indent, node[1])
        else:
            self.compute(indent, op)
        return False

    def extra(self, indent: int, sub: int):
        if sub in (2, 3, 6, 7):
            top = _MASK[32 if sub < 4 else 64]
            self.keep(indent, f"clamp({self.stack.pop()}, {top}{'' if sub % 2 else ' >> 1'}, {sub % 2})")
        elif sub in (10, 11):
            size, source, at = self.stack.pop(), self.stack.pop(), self.stack.pop()
            self.line(indent, f"{'copy' if sub == 10 else 'fill'}({at}, {source}, {size})")
        else:
            raise NotImplementedError(f"opcode 0xfc {sub}")

    def compute(self, indent: int, op: int):
        stack = self.stack
        bits = 32 if op in range(0x45, 0x50) or op in range(0x67, 0x79) else 64
        mask, sign = _MASK[bits], _SIGN[bits]
        if op in (0x45, 0x50):
            return self.push(indent, f"(not {stack.pop()})")
        if 0x46 <= op <= 0x4F or 0x51 <= op <= 0x5A:
            b, a, how = stack.pop(), stack.pop(), _COMPARE[op - (0x46 if bits == 32 else 0x51)]
            if how.endswith("s"):
                return self.push(indent, f"(({a} ^ {sign}) {how[:-1]} ({b} ^ {sign}))")
            return self.push(indent, f"({a} {how} {b})")
        if 0x61 <= op <= 0x66:
            b, a = stack.pop(), stack.pop()
            return self.push(indent, f"({a} {('==', '!=', '<', '>', '<=', '>=')[op - 0x61]} {b})")
        if op in (0x67, 0x79):
            return self.push(indent, f"({bits} - ({stack.pop()} + 0).bit_length())")
        if op in (0x68, 0x7A):
            return self.keep(indent, f"trailing({stack.pop()}, {bits})")
        if op in (0x69, 0x7B):
            return self.push(indent, f"bin({stack.pop()}).count('1')")
        if 0x6A <= op <= 0x78 or 0x7C <= op <= 0x8A:
            b, a, how = stack.pop(), stack.pop(), _ARITHMETIC[op - (0x6A if bits == 32 else 0x7C)]
            return self.arithmetic(indent, a, b, how, bits, mask, sign)
        if 0xA0 <= op <= 0xA3:
            b, a = stack.pop(), stack.pop()
            return self.push(indent, f"({a} {'+-*/'[op - 0xA0]} {b})")
        a = stack.pop()
        if op == 0xA7:
            self.push(indent, f"({a} & {_MASK[32]})")
        elif op == 0xAC:
            self.push(indent, f"((({a} ^ {_SIGN[32]}) - {_SIGN[32]}) & {_MASK[64]})")
        elif op == 0xAD:
            stack.append(a)
        elif op in (0xB8, 0xBA):
            self.push(indent, f"float({a})")
        elif op in (0xC0, 0xC1, 0xC2, 0xC3, 0xC4):
            half = {0xC0: 0x80, 0xC1: 0x8000, 0xC2: 0x80, 0xC3: 0x8000, 0xC4: 0x80000000}[op]
            self.push(indent, f"((({a} & {2 * half - 1}) ^ {half}) - {half} & {_MASK[32 if op < 0xC2 else 64]})")
        else:
            raise NotImplementedError(f"opcode 0x{op:02x}")

    def arithmetic(self, indent: int, a: str, b: str, how: str, bits: int, mask: str, sign: str):
        shift = str(int(b) % bits) if b.isdigit() else f"({b} & {bits - 1})"
        if how in ("&", "|", "^"):
            self.push(indent, f"({a} {how} {b})")
        elif how in ("+", "-", "*"):
            self.push(indent, f"({a} {how} {b} & {mask})")
        elif how in ("/", "%"):
            self.keep(indent, f"{a} {'//' if how == '/' else '%'} {b}")
        elif how in ("/s", "%s"):
            self.keep(indent, f"signed({a}, {b}, {bits}, {how == '/s'})")
        elif how == "<<":
            self.push(indent, f"({a} << {shift} & {mask})")
        elif how == ">>":
            self.push(indent, f"({a} >> {shift})")
        elif how == ">>s":
            self.push(indent, f"(({a} ^ {sign}) - {sign} >> {shift} & {mask})")
        else:
            other = str(bits - int(shift)) if shift.isdigit() else f"({bits} - {shift})"
            left, right = (shift, other) if how == "rotl" else (other, shift)
            self.keep(indent, f"({a} << {left} | {a} >> {right}) & {mask}")


def _trailing(value: int, bits: int) -> int:
    return (value & -value).bit_length() - 1 if value else bits


def _signed(a: int, b: int, bits: int, divide: bool) -> int:
    half, full = 1 << (bits - 1), 1 << bits
    a, b = (a ^ half) - half, (b ^ half) - half
    quotient = abs(a) // abs(b)
    if (a < 0) != (b < 0):
        quotient = -quotient
    return (quotient if divide else a - b * quotient) % full


def _clamp(value: float, top: int, unsigned: int) -> int:
    if math.isnan(value):
        return 0
    low = 0 if unsigned else -top - 1
    whole = int(min(max(value, low), top)) if math.isfinite(value) else (top if value > 0 else low)
    return whole & (top if unsigned else 2 * top + 1)


class Module:
    def __init__(self, data: bytes):
        if data[:8] != b"\0asm\1\0\0\0":
            raise ValueError("not a WebAssembly module")
        self.types, self.functions, self.exports = [], [], {}
        self.memory, table, self.globals, bodies = bytearray(), [], [], []
        r = _Reader(data, 8)
        while r.pos < len(data):
            section, size = r.byte(), r.uint()
            end = r.pos + size
            if section == 1:
                for _ in range(r.uint()):
                    r.byte()
                    self.types.append((len(r.take(r.uint())), len(r.take(r.uint()))))
            elif section == 2:
                if r.uint():
                    raise NotImplementedError("imports")
            elif section == 3:
                self.functions = [r.uint() for _ in range(r.uint())]
            elif section == 4:
                for _ in range(r.uint()):
                    r.byte()
                    limits = r.byte()
                    table += [None] * r.uint()
                    if limits & 1:
                        r.uint()
            elif section == 5 and r.uint():
                limits = r.byte()
                self.memory = bytearray(r.uint() * _PAGE)
                self.limit = r.uint() if limits & 1 else _PAGE
            elif section == 6:
                for _ in range(r.uint()):
                    r.take(2)
                    self.globals.append(r.constant())
            elif section == 7:
                for _ in range(r.uint()):
                    name = r.take(r.uint()).decode()
                    self.exports[name] = (r.byte(), r.uint())
            elif section == 9:
                for _ in range(r.uint()):
                    if r.uint():
                        raise NotImplementedError("element segments")
                    at = r.constant()
                    for i in range(r.uint()):
                        table[at + i] = r.uint()
            elif section == 10:
                for _ in range(r.uint()):
                    size = r.uint()
                    stop = r.pos + size
                    locals_ = []
                    for _ in range(r.uint()):
                        n = r.uint()
                        locals_ += ["0.0" if r.byte() in (0x7C, 0x7D) else "0"] * n
                    bodies.append((locals_, _body(r)[0]))
                    r.pos = stop
            elif section == 11:
                for _ in range(r.uint()):
                    if r.uint():
                        raise NotImplementedError("data segments")
                    at = r.constant()
                    chunk = r.take(r.uint())
                    self.memory[at:at + len(chunk)] = chunk
            r.pos = end
        self._build(bodies, table)

    def kind_of(self, function: int) -> tuple[int, int]:
        return self.types[self.functions[function]]

    def _build(self, bodies: list, table: list):
        lines = []
        for index, (locals_, body) in enumerate(bodies):
            params, results = self.kind_of(index)
            writer = _Writer(self, params, results)
            lines.append(f"def f{index}({', '.join(f'v{i}' for i in range(params))}):")
            lines += [f" v{params + i} = {zero}" for i, zero in enumerate(locals_)]
            lines.append(" b = 0")
            writer.block(1, body)
            lines += writer.lines
            if results and writer.stack:
                lines.append(f" return {writer.stack[-1]}")
        scope = {"M": self.memory, "G": self.globals, "Trap": Trap, "trailing": _trailing, "signed": _signed,
                 "clamp": _clamp, "grow": self._grow, "copy": self._copy, "fill": self._fill}
        for code in "bBhHiIQd":
            scope[f"L{ord(code)}"] = struct.Struct("<" + code).unpack_from
            scope[f"S{ord(code)}"] = struct.Struct("<" + code).pack_into
        exec(compile("\n".join(lines), "<wasm>", "exec"), scope)
        scope["T"] = [None if f is None else scope[f"f{f}"] for f in table]
        self._scope = scope

    def _grow(self, pages: int) -> int:
        old = len(self.memory) // _PAGE
        if old + pages > self.limit:
            return 0xFFFFFFFF
        self.memory.extend(bytes(pages * _PAGE))
        return old

    def _copy(self, at: int, source: int, size: int):
        if max(at, source) + size > len(self.memory):
            raise Trap("out of bounds")
        self.memory[at:at + size] = self.memory[source:source + size]

    def _fill(self, at: int, value: int, size: int):
        if at + size > len(self.memory):
            raise Trap("out of bounds")
        self.memory[at:at + size] = bytes([value & 0xFF]) * size

    def __getitem__(self, name: str):
        kind, index = self.exports[name]
        if kind != 0:
            raise KeyError(name)
        return self._scope[f"f{index}"]
