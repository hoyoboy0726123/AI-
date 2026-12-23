"""用虛擬序列埠假裝六顆 STS3215，講真的 Feetech 協定（只有 Linux／macOS 能用）。"""

import os
import threading
import tty

MODEL, OFFSET, TORQUE, GOAL, PRESENT, VOLT, TEMP = 3, 31, 40, 42, 56, 62, 63


class FakeServos:
    def __init__(self, volts=12.0, ids=range(1, 7)):
        self.master, slave = os.openpty()
        tty.setraw(self.master)
        tty.setraw(slave)
        self.port = os.ttyname(slave)
        self._slave = slave
        self.mem = {i: bytearray(128) for i in ids}
        self.actual = dict.fromkeys(ids, 1500)  # 編碼器真正的位置（還沒扣掉歸零補償）
        self.log = []  # (馬達, 位址, 資料)，依寫入順序
        for m in self.mem.values():
            m[0], m[1] = 3, 10
            self._put(m, MODEL, 777)
            self._put(m, 11, 4095)
            m[VOLT], m[TEMP] = int(volts * 10), 30
        self._stop = False
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    @staticmethod
    def _put(mem, addr, value):
        mem[addr : addr + 2] = int(value).to_bytes(2, "little")

    def word(self, motor, addr):
        return int.from_bytes(self.mem[motor][addr : addr + 2], "little")

    def _offset(self, motor):
        raw = self.word(motor, OFFSET)
        return -(raw & 0x7FF) if raw & 0x800 else raw & 0x7FF

    def torque(self):
        return [self.mem[i][TORQUE] for i in self.mem]

    def _refresh(self, motor):
        self._put(self.mem[motor], PRESENT, (self.actual[motor] - self._offset(motor)) % 4096)

    def _write(self, motor, addr, data):
        if motor not in self.mem:
            return
        self.log.append((motor, addr, bytes(data)))
        self.mem[motor][addr : addr + len(data)] = data
        if self.mem[motor][TORQUE] and addr in (GOAL, TORQUE):  # 出力時立刻到目標
            self.actual[motor] = (self.word(motor, GOAL) + self._offset(motor)) % 4096

    def _reply(self, motor, data=b""):
        body = bytes([motor, len(data) + 2, 0]) + bytes(data)
        os.write(self.master, b"\xff\xff" + body + bytes([~sum(body) & 0xFF]))

    def _read(self, motor, addr, size):
        if motor in self.mem:
            self._refresh(motor)
            self._reply(motor, self.mem[motor][addr : addr + size])

    def _serve(self):
        buf = b""
        while not self._stop:
            try:
                buf += os.read(self.master, 1024)
            except OSError:
                return
            while len(buf) >= 4:
                start = buf.find(b"\xff\xff")
                if start < 0:
                    buf = b""
                    break
                buf = buf[start:]
                if len(buf) < 4 or len(buf) < buf[3] + 4:
                    break
                motor, size = buf[2], buf[3]
                op, params, buf = buf[4], buf[5 : 3 + size], buf[4 + size :]
                if op == 1 and motor in self.mem:
                    self._reply(motor)
                elif op == 2:
                    self._read(motor, params[0], params[1])
                elif op == 3:
                    self._write(motor, params[0], params[1:])
                    if motor in self.mem:
                        self._reply(motor)
                elif op == 0x82:
                    for m in params[2:]:
                        self._read(m, params[0], params[1])
                elif op == 0x83:
                    addr, n = params[0], params[1]
                    for k in range(2, len(params), n + 1):
                        self._write(params[k], addr, params[k + 1 : k + 1 + n])

    def close(self):
        self._stop = True
        for fd in (self._slave, self.master):
            try:
                os.close(fd)
            except OSError:
                pass
