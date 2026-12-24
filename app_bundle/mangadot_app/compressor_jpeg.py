"""Crops, turns and mirrors a JPEG without decoding its picture, so no quality is lost.

A JPEG stores blocks of 8 x 8 numbers. Moving whole blocks around, swapping the numbers
in a block and changing their signs is enough to turn or mirror it. Because blocks can't
be cut, a crop starts on the block grid (8 or 16 pixels), and a side that isn't a whole
number of blocks can't become the left or top one: its last few pixels are cut off.

Only 8-bit Huffman JPEGs, plain or progressive, are understood. Everything else raises
Unsupported. The result is a plain JPEG; packing it well is left to mozjpeg.
"""
from array import array

MIRROR, FLIP, TRANSPOSE = "mirror", "flip", "transpose"
# What has to be done to show a picture with this EXIF orientation the right way up.
ORIENTATION = {1: (), 2: (MIRROR,), 3: (MIRROR, FLIP), 4: (FLIP,), 5: (TRANSPOSE,), 6: (TRANSPOSE, MIRROR),
               7: (TRANSPOSE, MIRROR, FLIP), 8: (TRANSPOSE, FLIP)}
TURN = {0: (), 90: (TRANSPOSE, MIRROR), 180: (MIRROR, FLIP), 270: (TRANSPOSE, FLIP)}


class Unsupported(Exception):
    pass


def _zigzag():
    order = sorted(((row, col) for row in range(8) for col in range(8)),
                   key=lambda p: (p[0] + p[1], p[0] if (p[0] + p[1]) % 2 else p[1]))
    return order


_ORDER = _zigzag()                                      # zigzag position -> (row, column)
_PLACE = {spot: i for i, spot in enumerate(_ORDER)}
_SWAPPED = [_PLACE[col, row] for row, col in _ORDER]


class _Component:
    def __init__(self, ident, across, down, table):
        self.ident, self.across, self.down, self.table = ident, across, down, table
        self.wide = self.high = 0                       # size in blocks, with the filling
        self.used_wide = self.used_high = 0             # without it
        self.numbers = None                             # 64 a block, zigzag


class _Picture:
    def __init__(self):
        self.width = self.height = self.restart = 0
        self.components, self.tables, self.extras = [], {}, []

    def mcu(self):
        """Size in pixels of the smallest piece that can be moved."""
        return 8 * max(c.across for c in self.components), 8 * max(c.down for c in self.components)


# ------------------------------------------------------------------ reading

class _Codes:
    """A Huffman table that looks 16 bits ahead. For each it knows how many bits the
    code and its number take together, the run of zeros and the number."""

    def __init__(self, counts, symbols):
        self.lengths, self.symbols = [0] * 65536, [0] * 65536
        code = at = 0
        for size, count in enumerate(counts, 1):
            for _ in range(count):
                first, room = code << (16 - size), 1 << (16 - size)
                if first + room > 65536 or at >= len(symbols):
                    raise Unsupported("a damaged code table")
                self.lengths[first:first + room] = [size] * room
                self.symbols[first:first + room] = [symbols[at]] * room
                code, at = code + 1, at + 1
            code <<= 1


class _Bits:
    """The bits of one stretch between restart markers."""

    def __init__(self, data):
        self.data, self.at = data.replace(b"\xff\x00", b"\xff") + bytes(32), 0
        self.held, self.count = 0, 0

    def fill(self):
        if self.at >= len(self.data):
            raise Unsupported("the picture ends too early")
        self.held = ((self.held & ((1 << self.count) - 1)) << 128) | int.from_bytes(
            self.data[self.at:self.at + 16].ljust(16, b"\0"), "big")
        self.at += 16
        self.count += 128

    def take(self, n):
        if not n:
            return 0
        if self.count < n:
            self.fill()
        self.count -= n
        return (self.held >> self.count) & ((1 << n) - 1)

    def symbol(self, codes):
        if self.count < 16:
            self.fill()
        ahead = (self.held >> (self.count - 16)) & 0xFFFF
        length = codes.lengths[ahead]
        if not length:
            raise Unsupported("a damaged picture")
        self.count -= length
        return codes.symbols[ahead]

    def number(self, size):
        value = self.take(size)
        return value if not size or value >> (size - 1) else value - (1 << size) + 1


def _plain_block(bits, numbers, base, dc, ac, before, _start, _end, _low):
    """A block of a JPEG that isn't progressive. By far the most time goes here."""
    before += bits.number(bits.symbol(dc))
    numbers[base] = before
    lengths, symbols = ac.lengths, ac.symbols
    k, held, count = 1, bits.held, bits.count
    while k < 64:
        if count < 32:
            bits.held, bits.count = held, count
            bits.fill()
            held, count = bits.held, bits.count
        ahead = (held >> (count - 16)) & 0xFFFF
        count -= lengths[ahead] or 99999
        symbol = symbols[ahead]
        size = symbol & 15
        if size:
            k += symbol >> 4
            count -= size
            value = (held >> count) & ((1 << size) - 1)
            if not value >> (size - 1):
                value -= (1 << size) - 1
            if k > 63:
                raise Unsupported("a damaged picture")
            numbers[base + k] = value
            k += 1
        elif symbol == 0xF0:
            k += 16
        else:
            break
    if count < 0:
        raise Unsupported("a damaged picture")
    bits.held, bits.count = held, count
    return before


class _Progressive:
    """The four kinds of scans of a progressive JPEG."""

    def __init__(self):
        self.skip = 0                                   # blocks that end right away

    def dc_first(self, bits, numbers, base, dc, _ac, before, _start, _end, low):
        before += bits.number(bits.symbol(dc))
        numbers[base] = before << low
        return before

    def dc_more(self, bits, numbers, base, _dc, _ac, before, _start, _end, low):
        if bits.take(1):
            numbers[base] |= 1 << low
        return before

    def ac_first(self, bits, numbers, base, _dc, ac, before, start, end, low):
        if self.skip:
            self.skip -= 1
            return before
        k = start
        while k <= end:
            symbol = bits.symbol(ac)
            run, size = symbol >> 4, symbol & 15
            if size:
                k += run
                if k > 63:
                    raise Unsupported("a damaged picture")
                numbers[base + k] = bits.number(size) * (1 << low)
                k += 1
            elif run == 15:
                k += 16
            else:
                self.skip = (1 << run) - 1 + bits.take(run)
                break
        return before

    def ac_more(self, bits, numbers, base, _dc, ac, before, start, end, low):
        step, k = 1 << low, start

        def refine(spot):
            value = numbers[spot]
            if bits.take(1) and not abs(value) & step:
                numbers[spot] = value + step if value > 0 else value - step

        if not self.skip:
            while k <= end:
                symbol = bits.symbol(ac)
                run, size = symbol >> 4, symbol & 15
                new = 0
                if size:
                    new = step if bits.take(1) else -step
                elif run != 15:
                    self.skip = (1 << run) + bits.take(run)
                    break
                while k <= end:
                    if numbers[base + k]:
                        refine(base + k)
                    elif run:
                        run -= 1
                    else:
                        if new:
                            numbers[base + k] = new
                        k += 1
                        break
                    k += 1
        if self.skip:
            for spot in range(base + k, base + end + 1):
                if numbers[spot]:
                    refine(spot)
            self.skip -= 1
        return before


def _stretches(data, at):
    """([bytes between restart markers], where the next marker is)."""
    pieces, start = [], at
    while True:
        at = data.find(b"\xff", at)
        if at < 0 or at + 1 >= len(data):
            pieces.append(data[start:])
            return pieces, len(data)
        after = data[at + 1]
        if after == 0:
            at += 2
        elif 0xD0 <= after <= 0xD7:
            pieces.append(data[start:at])
            at = start = at + 2
        elif after == 0xFF:
            at += 1
        else:
            pieces.append(data[start:at])
            return pieces, at


def _read_scan(picture, header, data, at, dc_codes, ac_codes, progressive):
    count = header[0]
    if len(header) < 4 + 2 * count or not count:
        raise Unsupported("a damaged picture")
    parts = []
    for i in range(count):
        ident, tables = header[1 + 2 * i], header[2 + 2 * i]
        component = next((c for c in picture.components if c.ident == ident), None)
        if component is None:
            raise Unsupported("a damaged picture")
        parts.append((component, dc_codes.get(tables >> 4), ac_codes.get(tables & 15)))
    start, end, high, low = header[1 + 2 * count], header[2 + 2 * count], header[3 + 2 * count] >> 4, header[3 + 2 * count] & 15
    if progressive:
        kinds = _Progressive()
        block = (kinds.dc_more if high else kinds.dc_first) if start == 0 else (kinds.ac_more if high else kinds.ac_first)
        if end > 63 or start > end or (start and count > 1):
            raise Unsupported("a damaged picture")
    else:
        kinds, block = None, _plain_block
    for _component, dc, ac in parts:
        if (dc is None and start == 0 and not high) or (ac is None and (start or not progressive)):
            raise Unsupported("a missing code table")

    # The blocks of one restart piece after another, in the order they are stored.
    if count == 1:
        component, dc, ac = parts[0]
        row_starts = range(0, component.used_high * component.wide, component.wide)
        units = [((component, 0, dc, ac, (first + x) * 64),) for first in row_starts for x in range(component.used_wide)]
    else:
        across, down = (max(getattr(c, side) for c in picture.components) for side in ("across", "down"))
        mcus_wide, mcus_high = -(-picture.width // (8 * across)), -(-picture.height // (8 * down))
        units = [tuple((c, i, dc, ac, ((my * c.down + v) * c.wide + mx * c.across + h) * 64)
                       for i, (c, dc, ac) in enumerate(parts) for v in range(c.down) for h in range(c.across))
                 for my in range(mcus_high) for mx in range(mcus_wide)]
    pieces, at = _stretches(data, at)
    each = picture.restart or len(units)
    if len(pieces) * each < len(units):
        raise Unsupported("the picture ends too early")
    for first, piece in zip(range(0, len(units), each), pieces):
        bits, before = _Bits(piece), [0] * count
        if kinds is not None:
            kinds.skip = 0
        for unit in units[first:first + each]:
            for component, i, dc, ac, base in unit:
                before[i] = block(bits, component.numbers, base, dc, ac, before[i], start, end, low)
        if bits.at * 8 - bits.count > (len(bits.data) - 32) * 8 + 64:
            raise Unsupported("the picture ends too early")
    return at


def _read(data):
    if data[:2] != b"\xff\xd8":
        raise Unsupported("not a JPEG")
    picture, at, progressive = _Picture(), 2, False
    dc_codes, ac_codes, scans = {}, {}, 0
    while True:
        while at < len(data) and data[at] != 0xFF:
            at += 1
        while at < len(data) and data[at] == 0xFF:
            at += 1
        if at >= len(data):
            if scans:
                break                                   # no end marker: common enough
            raise Unsupported("the picture ends too early")
        marker = data[at]
        at += 1
        if marker == 0xD9:
            break
        if marker == 1 or 0xD0 <= marker <= 0xD8:
            continue
        size = int.from_bytes(data[at:at + 2], "big")
        body = data[at + 2:at + size]
        at += size
        if size < 2 or len(body) != size - 2:
            raise Unsupported("the picture ends too early")
        if marker == 0xDB:
            while body:
                if body[0] >> 4:                        # 16-bit numbers
                    picture.tables[body[0] & 15] = [int.from_bytes(body[1 + 2 * i:3 + 2 * i], "big") for i in range(64)]
                    body = body[129:]
                else:
                    picture.tables[body[0] & 15] = list(body[1:65])
                    body = body[65:]
        elif marker == 0xC4:
            while len(body) >= 17:
                total = sum(body[1:17])
                (ac_codes if body[0] >> 4 else dc_codes)[body[0] & 15] = _Codes(body[1:17], body[17:17 + total])
                body = body[17 + total:]
        elif marker in (0xC0, 0xC1, 0xC2):
            progressive = marker == 0xC2
            if body[0] != 8 or picture.components:
                raise Unsupported("an unusual kind of JPEG")
            picture.height, picture.width = int.from_bytes(body[1:3], "big"), int.from_bytes(body[3:5], "big")
            if not picture.width or not picture.height or body[5] not in (1, 3, 4) or len(body) < 6 + 3 * body[5]:
                raise Unsupported("an unusual kind of JPEG")
            for i in range(body[5]):
                ident, sampling, table = body[6 + 3 * i:9 + 3 * i]
                picture.components.append(_Component(ident, sampling >> 4, sampling & 15, table))
            if len(picture.components) == 1:            # then the sampling means nothing
                picture.components[0].across = picture.components[0].down = 1
            if any(not 1 <= n <= 4 for c in picture.components for n in (c.across, c.down)):
                raise Unsupported("an unusual kind of JPEG")
            across, down = (max(getattr(c, side) for c in picture.components) for side in ("across", "down"))
            for c in picture.components:
                c.wide = -(-picture.width // (8 * across)) * c.across
                c.high = -(-picture.height // (8 * down)) * c.down
                c.used_wide = -(-(-(-picture.width * c.across // across)) // 8)
                c.used_high = -(-(-(-picture.height * c.down // down)) // 8)
                c.numbers = array("i", bytes(4 * 64 * c.wide * c.high))
        elif 0xC3 <= marker <= 0xCF:
            raise Unsupported("an unusual kind of JPEG")
        elif marker == 0xDD:
            picture.restart = int.from_bytes(body[:2], "big")
        elif marker == 0xDA:
            if not picture.components:
                raise Unsupported("a damaged picture")
            at = _read_scan(picture, body, data, at, dc_codes, ac_codes, progressive)
            scans += 1
        elif 0xE0 <= marker <= 0xEF or marker == 0xFE:
            picture.extras.append((marker, body))
    if not scans or any(c.table not in picture.tables for c in picture.components):
        raise Unsupported("a damaged picture")
    return picture


# ------------------------------------------------------------------ writing

def _standard_codes(dc_counts, first_symbols, others):
    """{symbol: bits as text}. Any complete table will do: mozjpeg makes better ones."""
    codes, code, symbols = {}, 0, iter([*first_symbols, *others])
    for size, count in enumerate(dc_counts, 1):
        for _ in range(count):
            codes[next(symbols)] = format(code, f"0{size}b")
            code += 1
        code <<= 1
    return codes


_DC_COUNTS = (0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0)
_DC_SYMBOLS = tuple(range(12))
# Short codes for what is common in every picture, eight and more bits for the rest.
_AC_COMMON = (0x01, 0x02, 0x00, 0x03, 0x11, 0x04, 0x21, 0x12, 0x31, 0x05, 0x41, 0x51, 0x13, 0x61, 0x22, 0x71)
_AC_SYMBOLS = _AC_COMMON + tuple(s for s in (run << 4 | size for run in range(16) for size in range(1, 11)) if s not in _AC_COMMON) \
    + (0xF0,)
_AC_COUNTS = (0, 2, 1, 2, 3, 3, 3, 2, 0, 0, 0, 146, 0, 0, 0, 0)


def _bit_texts(limit=2048):
    """How each number is written: its size, and its bits as text."""
    out = {}
    for value in range(1, limit):
        size = value.bit_length()
        out[value] = size, format(value, f"0{size}b")
        out[-value] = size, format(value ^ ((1 << size) - 1), f"0{size}b")
    return out


def _segment(marker, body):
    return bytes((0xFF, marker)) + (len(body) + 2).to_bytes(2, "big") + body


def _write(picture, keep):
    dc_codes = _standard_codes(_DC_COUNTS, _DC_SYMBOLS, ())
    ac_codes = _standard_codes(_AC_COUNTS, _AC_SYMBOLS, ())
    texts = _bit_texts(4096)
    texts[0] = 0, ""
    pairs = {}                                          # (run, number) -> bits, filled as they come up

    def pair(run, value):
        size, text = texts[value]
        if size > 10:
            raise Unsupported("an unusual kind of JPEG")
        pairs[run, value] = made = ac_codes[0xF0] * (run >> 4) + ac_codes[(run & 15) << 4 | size] + text
        return made

    mcu_wide, mcu_high = picture.mcu()
    across, down = -(-picture.width // mcu_wide), -(-picture.height // mcu_high)
    out, end = [], ac_codes[0]
    before = [0] * len(picture.components)
    layout = [(i, c, v, h) for i, c in enumerate(picture.components) for v in range(c.down) for h in range(c.across)]
    body = bytearray()
    for my in range(down):
        for mx in range(across):
            for i, c, v, h in layout:
                base = ((my * c.down + v) * c.wide + mx * c.across + h) * 64
                block = c.numbers[base:base + 64]
                size, text = texts[block[0] - before[i]]
                before[i] = block[0]
                out.append(dc_codes[size] + text)
                last = 0
                for k, value in enumerate(block):
                    if value and k:
                        out.append(pairs.get((k - last - 1, value)) or pair(k - last - 1, value))
                        last = k
                if last < 63:
                    out.append(end)
        # Whole bytes are packed after each row, so a large page needs little memory.
        row = "".join(out)
        whole = len(row) // 8 * 8 if my < down - 1 else -(-len(row) // 8) * 8
        out = [row[whole:]]
        row = row[:whole].ljust(whole, "1")
        body += int(row or "0", 2).to_bytes(whole // 8, "big").replace(b"\xff", b"\xff\x00")

    made = [b"\xff\xd8"]
    made += [_segment(marker, extra) for marker, extra in picture.extras if keep(marker, extra)]
    for number, table in sorted(picture.tables.items()):
        wide = max(table) > 255
        made.append(_segment(0xDB, bytes((wide << 4 | number,)) + b"".join(v.to_bytes(2 if wide else 1, "big") for v in table)))
    made.append(_segment(0xC1 if any(max(t) > 255 for t in picture.tables.values()) else 0xC0, b"\x08"
                         + picture.height.to_bytes(2, "big") + picture.width.to_bytes(2, "big") + bytes((len(picture.components),))
                         + b"".join(bytes((c.ident, c.across << 4 | c.down, c.table)) for c in picture.components)))
    made.append(_segment(0xC4, b"\x00" + bytes(_DC_COUNTS) + bytes(_DC_SYMBOLS)))
    made.append(_segment(0xC4, b"\x10" + bytes(_AC_COUNTS) + bytes(_AC_SYMBOLS)))
    made.append(_segment(0xDA, bytes((len(picture.components),))
                         + b"".join(bytes((c.ident, 0)) for c in picture.components) + b"\x00\x3f\x00"))
    return b"".join(made) + bytes(body) + b"\xff\xd9"


# ------------------------------------------------------------------ changing

def _cut(picture, left, top, width, height):
    """Keeps a part. left and top must be on the block grid."""
    mcu_wide, mcu_high = picture.mcu()
    columns, rows = -(-width // mcu_wide), -(-height // mcu_high)
    for c in picture.components:
        x, y = left // mcu_wide * c.across, top // mcu_high * c.down
        wide, high = columns * c.across, rows * c.down
        if (x, y, wide, high) != (0, 0, c.wide, c.high):
            kept = array("i")
            for row in range(y, y + high):
                kept.extend(c.numbers[(row * c.wide + x) * 64:(row * c.wide + x + wide) * 64])
            c.numbers, c.wide, c.high = kept, wide, high
    picture.width, picture.height = width, height


def _move(picture, step):
    """Mirrors, flips or transposes every block, and the order they are in."""
    if step == TRANSPOSE:
        picture.tables = {n: [table[_SWAPPED[k]] for k in range(64)] for n, table in picture.tables.items()}
    signs = [-1 if (spot[1] if step == MIRROR else spot[0]) % 2 else 1 for spot in _ORDER]
    odd = [k for k in range(64) if signs[k] < 0]
    for c in picture.components:
        old, new = c.numbers, array("i")
        wide, high = c.wide, c.high
        if step == TRANSPOSE:
            for x in range(wide):
                for y in range(high):
                    block = old[(y * wide + x) * 64:(y * wide + x + 1) * 64]
                    new.extend([block[k] for k in _SWAPPED])
            c.wide, c.high, c.across, c.down = high, wide, c.down, c.across
        else:
            for y in (range(high) if step == MIRROR else range(high - 1, -1, -1)):
                for x in (range(wide - 1, -1, -1) if step == MIRROR else range(wide)):
                    block = old[(y * wide + x) * 64:(y * wide + x + 1) * 64]
                    for k in odd:
                        if block[k]:
                            block[k] = -block[k]
                    new.extend(block)
        c.numbers = new
    if step == TRANSPOSE:
        picture.width, picture.height = picture.height, picture.width


def _turned_box(box, steps):
    """Where a box (0 to 1) of the finished picture lies before the steps are done."""
    left, top, right, bottom = box
    for step in reversed(steps):
        if step == MIRROR:
            left, right = 1 - right, 1 - left
        elif step == FLIP:
            top, bottom = 1 - bottom, 1 - top
        else:
            left, top, right, bottom = top, left, bottom, right
    return left, top, right, bottom


def transform(data, orientation=1, crop=(), steps=(), keep=lambda marker, body: True):
    """(new JPEG, pixels cut off the right, pixels cut off the bottom, both as stored).

    First the picture is put upright as `orientation` says, then cropped to `crop`
    (left, top, right, bottom from 0 to 1), then turned as `steps` says. The crop can
    come out up to one block larger on each side. keep(marker, body) decides which
    extra parts, such as a colour profile, stay in the file."""
    picture = _read(bytes(data))
    upright = ORIENTATION.get(orientation, ())
    left, top, right, bottom = _turned_box(crop or (0, 0, 1, 1), upright)
    steps = [*upright, *steps]
    # Which stored side ends up on the left or top: that one has to be whole blocks.
    mirrored = {"x": False, "y": False}
    axes = ["x", "y"]
    for step in steps:
        if step == TRANSPOSE:
            axes.reverse()
        else:
            axis = axes[0 if step == MIRROR else 1]
            mirrored[axis] = not mirrored[axis]
    lost, spans = [], []
    for low, high, full, unit, whole in ((left, right, picture.width, picture.mcu()[0], mirrored["x"]),
                                         (top, bottom, picture.height, picture.mcu()[1], mirrored["y"])):
        first, last = round(low * full) // unit * unit, max(1, round(high * full))
        cut = 0
        if whole and last % unit:
            up = -(-last // unit) * unit
            if up <= full:
                last = up
            else:
                last, cut = last // unit * unit, last % unit
        if last <= first:
            raise Unsupported("the part to keep is smaller than a block")
        spans.append((first, last - first))
        lost.append(cut)
    (x, width), (y, height) = spans
    if (x, y, width, height) != (0, 0, picture.width, picture.height):
        _cut(picture, x, y, width, height)
    for step in steps:
        _move(picture, step)
    return _write(picture, keep), lost[0], lost[1]
