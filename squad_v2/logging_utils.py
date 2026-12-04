"""Redacted file logs and a bounded, thread-safe view for the desktop."""
from collections import deque
import copy
import logging
import re
import threading

EVENT_LABELS={'bleeding':'流血','incap':'濒死','death':'死亡','suppression':'压制（BETA）','bleeding_suppression':'流血 + 压制（BETA）',
              'vehicle_damage':'载具受损','vehicle_low_entry':'载具进入低档','vehicle_low_worsen':'载具低档恶化','vehicle_low':'载具低档持续'}
EVENT_LOGGER=logging.getLogger('squad.events')
EVENT_LOGGER.setLevel(logging.INFO)


def redact(text):
    text=re.sub(r'(?i)((?:token|pair_code|pairing_code)\s*=\s*|Bearer\s+)[^\s&\"\'<>\],;]+',r'\1[REDACTED]',text)
    text=re.sub(r'''(?i)(["'](?:token|api_token|dghub_token|squad_relay_secret|pair_code|pairing_code)["']\s*:\s*["'])[^"']*(["'])''',
                lambda match:match[1]+'[REDACTED]'+match[2],text)
    return text


def event_log(category,message,level=logging.INFO,**fields):
    def clean(value):return str(value).replace('\r',' ').replace('\n',' ')[:512]
    detail='；'.join(f'{clean(key)}={clean(value)}' for key,value in fields.items() if value is not None)
    label = '压制观察（BETA）' if category == '压制观察' else category
    EVENT_LOGGER.log(level,'[%s] %s%s',clean(label),clean(message),' · '+detail if detail else '')

class RedactingFormatter(logging.Formatter):
    def format(self,record):
        text=super().format(record)
        return redact(text)


class FriendlyFormatter(RedactingFormatter):
    def format(self,record):
        record=copy.copy(record)
        record.levelname={'INFO':'信息','WARNING':'提醒','ERROR':'错误','CRITICAL':'严重错误','DEBUG':'调试'}.get(record.levelname,record.levelname)
        return super().format(record)


class RecentLogHandler(logging.Handler):
    """No Tk access here: workers only append bounded text under a small lock."""
    def __init__(self,capacity=500):
        super().__init__(logging.INFO)
        self.rows=deque(maxlen=capacity);self.sequence=0;self.rows_lock=threading.Lock()
        self.setFormatter(FriendlyFormatter('%(asctime)s [%(levelname)s] %(message)s',datefmt='%H:%M:%S'))

    def emit(self,record):
        try:
            text=self.format(record)[:4096]
            with self.rows_lock:
                self.sequence+=1;self.rows.append((self.sequence,text))
        except Exception:self.handleError(record)

    def since(self,cursor):
        with self.rows_lock:
            if cursor>=self.sequence:return self.sequence,[]
            return self.sequence,[text for sequence,text in self.rows if sequence>cursor]

    def clear_view(self):
        with self.rows_lock:
            self.rows.clear();return self.sequence
