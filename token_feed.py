# -*- coding: utf-8 -*-
"""跟踪 Kimi Code 会话记录，汇总准实时的本地 token 计量。"""
import glob
import json
import os
import threading
import time
from datetime import datetime

POLL_INTERVAL = 0.75
DISCOVER_INTERVAL = 5.0
ACTIVE_TIMEOUT_MS = 5 * 60 * 1000
USAGE_KEYS = ("inputOther", "output", "inputCacheRead", "inputCacheCreation")


def empty_usage():
    return {key: 0 for key in USAGE_KEYS}


def add_usage(target, usage):
    for key in USAGE_KEYS:
        value = usage.get(key, 0)
        if isinstance(value, (int, float)):
            target[key] += int(value)


def input_total(usage):
    return sum(usage.get(key, 0) for key in USAGE_KEYS if key != "output")


def format_tokens(value):
    value = int(value or 0)
    if abs(value) < 1000:
        return str(value)
    if abs(value) < 1_000_000:
        return f"{value / 1000:.1f}k"
    return f"{value / 1_000_000:.2f}M"


class FileCursor:
    def __init__(self, offset=0):
        self.offset = offset
        self.pending = b""


class TokenFeed:
    def __init__(self, kimi_home=None):
        self.kimi_home = os.path.abspath(os.path.expanduser(
            kimi_home or os.environ.get("KIMI_CODE_HOME") or "~/.kimi-code"))
        self.data = None
        self.lock = threading.Lock()
        self.stop = False
        self.refresh_event = threading.Event()
        self.cursors = {}
        self.day = None
        self.today = empty_usage()
        self.seen_steps = set()
        self.active_steps = {}
        self.context_tokens = None
        self.context_time = 0
        self.turn_usage = None
        self.turn_time = 0
        self.model = None
        self.model_time = 0
        self.last_speed = None
        self.last_speed_time = 0
        self.last_output = 0
        self.last_activity = 0
        threading.Thread(target=self._loop, daemon=True).start()

    def _day_start_ms(self, now=None):
        now = now or datetime.now().astimezone()
        return int(now.replace(hour=0, minute=0, second=0,
                               microsecond=0).timestamp() * 1000)

    def _reset_day_if_needed(self):
        today = datetime.now().astimezone().date()
        if self.day == today:
            return
        self.day = today
        self.today = empty_usage()
        self.seen_steps.clear()

    def _wire_pattern(self):
        return os.path.join(self.kimi_home, "sessions", "*", "*",
                            "agents", "*", "wire.jsonl")

    def _discover(self):
        day_start = self._day_start_ms()
        for path in glob.glob(self._wire_pattern()):
            if path in self.cursors:
                continue
            try:
                stat = os.stat(path)
            except OSError:
                continue
            cursor = FileCursor()
            if stat.st_mtime * 1000 < day_start:
                cursor.offset = stat.st_size
            self.cursors[path] = cursor

    def _read_file(self, path, cursor):
        try:
            size = os.path.getsize(path)
            if size < cursor.offset:
                cursor.offset = 0
                cursor.pending = b""
            if size == cursor.offset:
                return
            with open(path, "rb") as f:
                f.seek(cursor.offset)
                while True:
                    chunk = f.read(1024 * 1024)
                    if not chunk:
                        break
                    data = cursor.pending + chunk
                    lines = data.split(b"\n")
                    cursor.pending = lines.pop()
                    for raw in lines:
                        try:
                            record = json.loads(raw.decode("utf-8"))
                        except (UnicodeDecodeError, json.JSONDecodeError):
                            continue
                        self._handle_record(path, record)
                    cursor.offset = f.tell()
        except (OSError, ValueError):
            return

    def _handle_record(self, path, record):
        record_type = record.get("type")
        timestamp = int(record.get("time") or time.time() * 1000)
        self.last_activity = max(self.last_activity, timestamp)

        if record_type == "context.append_loop_event":
            event = record.get("event") or {}
            event_type = event.get("type")
            if event_type == "step.begin":
                key = (path, event.get("turnId"), event.get("step"))
                self.active_steps[key] = timestamp
            elif event_type == "step.end":
                key = (path, event.get("turnId"), event.get("step"))
                self.active_steps.pop(key, None)
                step_id = event.get("uuid") or event.get("messageId")
                if timestamp >= self._day_start_ms() and (
                        not step_id or step_id not in self.seen_steps):
                    usage = event.get("usage") or {}
                    add_usage(self.today, usage)
                    if step_id:
                        self.seen_steps.add(step_id)
                    output = int(usage.get("output") or 0)
                    duration = event.get("llmStreamDurationMs") or 0
                    if (output >= 0 and duration > 0
                            and timestamp >= self.last_speed_time):
                        self.last_speed = output / (duration / 1000)
                        self.last_speed_time = timestamp
                        self.last_output = output
        elif record_type == "token_counting.measured":
            if timestamp >= self.context_time:
                self.context_tokens = int(record.get("tokens") or 0)
                self.context_time = timestamp
        elif record_type == "usage.record":
            if timestamp >= self.model_time:
                self.model = record.get("model") or self.model
                self.model_time = timestamp
            if record.get("usageScope") == "turn" and timestamp >= self.turn_time:
                usage = empty_usage()
                add_usage(usage, record.get("usage") or {})
                self.turn_usage = usage
                self.turn_time = timestamp

    def _snapshot(self):
        now_ms = int(time.time() * 1000)
        self.active_steps = {
            key: started for key, started in self.active_steps.items()
            if now_ms - started <= ACTIVE_TIMEOUT_MS
        }
        return {
            "available": bool(self.cursors),
            "active": bool(self.active_steps),
            "model": self.model,
            "context_tokens": self.context_tokens,
            "context_time": self.context_time,
            "turn": dict(self.turn_usage) if self.turn_usage else None,
            "turn_time": self.turn_time,
            "today": dict(self.today),
            "last_speed": self.last_speed,
            "last_speed_time": self.last_speed_time,
            "last_output": self.last_output,
            "last_activity": self.last_activity,
            "updated_at": now_ms,
        }

    def _scan(self, discover=True):
        self._reset_day_if_needed()
        if discover:
            self._discover()
        for path, cursor in list(self.cursors.items()):
            self._read_file(path, cursor)
        with self.lock:
            self.data = self._snapshot()

    def _loop(self):
        next_discover = 0.0
        while not self.stop:
            now = time.monotonic()
            discover = now >= next_discover
            self._scan(discover=discover)
            if discover:
                next_discover = now + DISCOVER_INTERVAL
            self.refresh_event.wait(POLL_INTERVAL)
            self.refresh_event.clear()

    def refresh_now(self):
        self.refresh_event.set()

    def snapshot(self):
        with self.lock:
            return dict(self.data) if self.data is not None else None
