import sys
import os
import time
import threading
import json
import queue
import shutil
from urllib.parse import unquote
from datetime import datetime, timedelta
from pathlib import Path
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtQml import QQmlApplicationEngine
from PyQt6.QtCore import QObject, pyqtSlot, pyqtSignal
from PyQt6.QtQuickControls2 import QQuickStyle
from core.chat_loop import proactive_turn, _afk_monitor_loop
from core import reply, Speaker, chat_log_write, memory_context, load_history, warm_up, remember_from_conversation
from core import clean_chat_log, chat, today, LOG_DIR
from tools import load_all_tools, generate_image, get_agenda_for_date, push_briefing_to_telegram, start_telegram
from tools.gcal import ACCOUNTS, get_calendar_events_for_date
from tools.gmail import search_emails, is_email_important
from core.llm import chat, strip_thinking
from core.speech import stream_transcripts
os.environ["QT_LOGGING_RULES"] = "qt.multimedia.ffmpeg*=false"

SANDBOX_DIR = Path(__file__).resolve().parent / "ava_sandbox"
SANDBOX_DIR.mkdir(parents=True, exist_ok=True)

def _run_and_send_brief(pathfile: Path, today_str: str):
    image_path = generate_image(get_agenda_for_date("today"))
    push_briefing_to_telegram(image_path)
    
    with open(pathfile, 'w', encoding="utf-8") as f:
        f.write(today_str)

def _morning_brief() -> str:
    log = Path(LOG_DIR)
    pathfile = log / "morning_chronicle.txt"

    log.mkdir(parents=True, exist_ok=True)
    pathfile.touch(exist_ok=True)

    with open(pathfile, 'r', encoding="utf-8") as f:
        last_log = f.read()

    today_str = str(today())

    if today_str in last_log:
        print("already exist")
        return "Morning briefing already deployed."
    else:
        threading.Thread(
            target=_run_and_send_brief, 
            args=(pathfile, today_str), 
            daemon=True
        ).start()
        return f"Deploying briefing for {today_str}..."

class AvaDaemon(QObject):
    proactiveAlertReady = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self._running = True
        self._notified_events = set()
        self._daemon_lock = threading.Lock()
        self.poll_interval_seconds = 180

    def start_background_loop(self):
        """Starts background monitoring thread."""
        threading.Thread(target=self._poll_loop, daemon=True).start()

    def _poll_loop(self):
        """Runs continuously in the background, checking for upcoming events and emails."""
        time.sleep(30)
        while self._running:
            if self._daemon_lock.acquire(blocking=False):
                try:
                    now = datetime.now().astimezone()
                    self._check_important_emails()
                    self._check_calendar_events(now)
                    self._check_script_triggers()
                except Exception as e:
                    print(f"Error in background loop: {e}")
                finally:
                    self._daemon_lock.release()
            print("running loop")
            time.sleep(self.poll_interval_seconds)

    def _check_important_emails(self):
        """Polls email and updates email_states.json for important unread emails."""
        for account in ACCOUNTS:
            print("checking email")
            try:
                state_file = Path(__file__).parent / "logs" / "email_states.json"
                state_file.parent.mkdir(parents=True, exist_ok=True)
                
                # Load tracked email states
                email_states = {}
                if state_file.exists():
                    try:
                        content = state_file.read_text(encoding="utf-8").strip()
                        if content:
                            email_states = json.loads(content)
                    except Exception as e:
                        print(f"[Daemon Error] Failed to read email states: {e}")

                res = search_emails(
                    query="in:inbox is:unread newer_than:7d -category:promotions -category:social",
                    max_results=50,
                    account_type=account
                )
                
                current_time = time.time()
                RECHECK_INTERVAL = 14400  # 4 hours in seconds
                
                fetched_messages = res.get("messages", [])
                state_changed = False

                for msg in fetched_messages:
                    msg_id = msg.get("id")
                    if not msg_id:
                        continue
                    
                    sender = msg.get("from", "Unknown")
                    subject = msg.get("subject", "(No subject)")
                    snippet = msg.get("snippet", "")

                    state = email_states.get(msg_id)

                    if state is None:
                        # Evaluate importance via fast LLM tier
                        is_imp = is_email_important(sender, subject, snippet)
                        email_states[msg_id] = {
                            "last_alert": current_time if is_imp else 0,
                            "is_important": is_imp,
                            "sender": sender,
                            "subject": subject,
                            "snippet": snippet
                        }
                        state_changed = True

                        if is_imp:
                            self.proactiveAlertReady.emit(
                                f"Important unread email on {account} from '{sender}' "
                                f"with subject '{subject}'. Preview: {snippet}. "
                                f"Notify the user concisely and offer to read or draft a reply."
                            )
                    else:
                        # Already tracked; check if due for a follow-up nag
                        if state.get("is_important"):
                            last_alert = state.get("last_alert", 0)
                            if current_time - last_alert >= RECHECK_INTERVAL:
                                state["last_alert"] = current_time
                                state_changed = True
                                self.proactiveAlertReady.emit(
                                    f"[Follow-up] You still haven't read this important email on {account} from '{state['sender']}' "
                                    f"with subject '{state['subject']}'. Preview: {state['snippet']}."
                                )

                # Save updated states back to disk safely
                state_file.write_text(json.dumps(email_states, indent=2), encoding="utf-8")
                if state_changed:
                    print(f"[Daemon] Updated email_states.json successfully.")

            except Exception as e:
                print(f"[Daemon Error] Email check failed: {e}")
                            
    def _check_calendar_events(self, current_time):
        """Checks for upcoming events and sends notifications if any are found."""
        today_date = current_time.date()
        
        for account in ACCOUNTS:
            try:
                events = get_calendar_events_for_date(today_date, account)
                
                for ev in events:
                    start_str = (ev.get("start") or {}).get("dateTime")
                    if not start_str:
                        continue

                    event_start = datetime.fromisoformat(start_str.replace("Z", "+00:00")).astimezone()
                    time_diff = (event_start - current_time).total_seconds() / 60  # in minutes

                    event_id = ev.get("id")
                    if 0 <= time_diff <= 20 and event_id not in self._notified_events:
                        self._notified_events.add(event_id)
                        summary = ev.get("summary", "No Title")
                        self.proactiveAlertReady.emit(f"Remind user: '{summary}' starts in about {int(time_diff)} minutes. Mention '{summary}' when notifying User.")

            except Exception as e:
                print(f"[Daemon Error] Calendar check failed for '{account}': {e}")

    def _check_script_triggers(self):
        """Check for local script flags"""
        # PLACEHOLDER
        pass

    def stop(self):
        self._running = False


class BackendProcessor(QObject):
    """Bridge between the QML window and the A.V.A core."""

    replyReady = pyqtSignal(str)
    levelChanged = pyqtSignal(float)
    _proactiveTrigger = pyqtSignal(str)
    _voicePrompt = pyqtSignal(str)

    def __init__(self, speaker):
        super().__init__()
        self.speaker = speaker
        self.history = load_history(turns=10)
        self._turn = 0 
        self._lock = threading.Lock() 
        speaker.textReady.connect(self.replyReady.emit)
        speaker.levelChanged.connect(self.levelChanged.emit)
        self._proactiveTrigger.connect(self._handle_proactive_event)
        self._voicePrompt.connect(self.process_data)
        self.last_uploaded_file: Path | None = None
        threading.Thread(target=lambda: chat([{"role": "user", "content": "hi"}], tier="fast", max_tokens=5), daemon=True).start()

    def trigger_proactive_alert(self, event_description: str):
        """Safe to call from background daemon thread at any time."""
        self._proactiveTrigger.emit(event_description)

    @pyqtSlot(str)
    def _handle_proactive_event(self, event_description: str):
        if self.speaker._busy or self._lock.locked():
            return
        reply_text = proactive_turn(
            event_description,
            self.history,
            cancelled=lambda: self._lock.locked() or self.speaker._busy,
        )
        if reply_text:
            self.speaker.speak(reply_text, show_text=reply_text)

    @pyqtSlot(str)                           
    def process_data(self, user_prompt):
        self._turn += 1
        turn = self._turn
        self.speaker.stop(flush_text=False)
        speech_gen = self.speaker.generation
        print(f"Received prompt: {user_prompt}")
        threading.Thread(target=self._work, args=(user_prompt, turn, speech_gen), daemon=True).start()

    @pyqtSlot(str)
    def handle_dropped_file(self, file_url_or_path: str):
        raw = file_url_or_path.strip()
        if raw.startswith("file:///"):
            raw = unquote(raw.removeprefix("file:///"))
        elif raw.startswith("file://"):
            raw = unquote(raw.removeprefix("file://"))
        else:
            raw = unquote(raw)

        src = Path(raw)
        if not src.exists() or not src.is_file():
            print(f"[Sandbox] Ignored invalid drop: {raw}")
            return
        dest = SANDBOX_DIR / src.name
        if dest.exists():
            dest = SANDBOX_DIR / f"{src.stem}_{int(time.time())}{src.suffix}"

        shutil.copy2(src, dest)
        self.last_uploaded_file = dest
        print(f"[Sandbox] File staged in sandbox: {dest}")

    def _remember(self, user_prompt, answer):
        messages = [{"role": "user", "content": user_prompt}]
        if answer is not None:
            messages.append({"role": "assistant", "content": answer})
        chat_log_write({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "messages": messages})
        self.history = (self.history + messages)[-20:]
    
    def _work(self, user_prompt, turn, speech_gen):

        clear_commands = {
                    "drop the file",
                    "drop file",
                    "clear the file",
                    "clear file",
                    "forget the file",
                    "remove the file",
                    "clear sandbox",
                }

        
        is_stale = lambda: turn != self._turn
        threading.Thread(target=remember_from_conversation,
                        args=(user_prompt, list(self.history[-4:])), daemon=True).start()
        answer = None
        with self._lock:
            if is_stale():
                self._remember(user_prompt, None)
                return

            normalized = user_prompt.lower().strip(" .!?\"'")
            if normalized in clear_commands or any(
                normalized.endswith(f" {cmd}") or normalized.startswith(f"{cmd} ")
                for cmd in clear_commands
            ):
                self.last_uploaded_file = None
                answer = "Dropped the active sandbox file."
                self._remember(user_prompt, answer)
                if not is_stale():
                    self.speaker.speak(answer, show_text=answer, generation=speech_gen)
                return

            try:
                current_file = self.last_uploaded_file
                prompt = user_prompt
                if current_file and current_file.exists():
                    prompt = (
                        f"[Sandbox file available: {current_file}]\n"
                        f"User request: {user_prompt}"
                    )
                answer = reply(
                    prompt,
                    self.history,
                    memory_text=memory_context(user_prompt),
                    cancelled=is_stale,
                )
            except Exception as e:
                answer = f"Error: {e}"
            self._remember(user_prompt, answer)
            if answer and not is_stale():
                t_spk = time.perf_counter()
                print("[Debug] calling speaker.speak()", flush=True)
                self.speaker.speak(answer, show_text=answer, generation=speech_gen)
                print(f"[Debug] speaker.speak() returned in {time.perf_counter() - t_spk:.2f}s", flush=True)

def _voice_listener_loop(backend: BackendProcessor):
    awake = False
    last_active = 0.0
    IDLE_TIMEOUT = 20.0  # Seconds of silence before going back to sleep
    short_commands = {"stop", "cancel", "quiet", "mute", "yes", "no"}
    sleep_commands = {"sleep", "goodbye", "bye", "nevermind", "never mind"}

    while True:
        try:
            for text in stream_transcripts():
                cleaned = text.strip()
                if not cleaned:
                    continue

                now = time.monotonic()
                words = [w.strip(".,!?\"'") for w in cleaned.lower().split()]
                if not words:
                    continue

                # Check if A.V.A is currently speaking or running a turn
                is_working = backend.speaker._busy or backend._lock.locked()

                # Go back to sleep if idle too long while she isn't working
                if awake and not is_working and (now - last_active) > IDLE_TIMEOUT:
                    awake = False
                    print("[Voice] Went back to sleep (idle timeout).")

                has_wake_word = "ava" in words or "eva" in words
                is_short_cmd = len(words) == 1 and words[0] in short_commands

                # Explicit sleep command
                if awake and cleaned.lower().strip(".,!?") in sleep_commands:
                    awake = False
                    print("[Voice] Going to sleep.")
                    continue

                # Wake her up if she's asleep
                if not awake:
                    if not has_wake_word and not is_short_cmd:
                        continue
                    awake = True
                    print("[Voice] Awake!")

                # Keep the session alive and forward the prompt
                last_active = now
                backend._voicePrompt.emit(cleaned)

        except Exception as e:
            print(f"[Voice Error] {e}")
            time.sleep(2)

if __name__ == "__main__":
    QQuickStyle.setStyle("Fusion")
    app = QGuiApplication(sys.argv)
    load_all_tools()       
    speaker = Speaker()   
    backend = BackendProcessor(speaker)
    threading.Thread(target=warm_up, daemon=True).start()   
    threading.Thread(target=clean_chat_log, daemon=True).start() 
    threading.Thread(target=start_telegram, args=(backend,), daemon=True).start()
    threading.Thread(target=_morning_brief, daemon=True).start()     
    threading.Thread(target=_afk_monitor_loop, daemon=True).start()         
    threading.Thread(target=_voice_listener_loop, args=(backend,), daemon=True).start()

    daemon = AvaDaemon()
    daemon.proactiveAlertReady.connect(backend.trigger_proactive_alert)
    daemon.start_background_loop()
    # ------------------------------------------

    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("backend", backend)

    engine.load(str(Path(__file__).parent / "orb.qml"))
    if not engine.rootObjects():
        sys.exit(-1)

    sys.exit(app.exec())