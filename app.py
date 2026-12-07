import sys
import os
import time
import threading
import json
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
os.environ["QT_LOGGING_RULES"] = "qt.multimedia.ffmpeg*=false"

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

    def start_background_loop(self):
        """Starts background monitoring the thread"""
        threading.Thread(target=self._poll_loop, daemon=True).start()

    def _poll_loop(self):
        """Runs continuously in the background, checking for upcoming events and sending notifications."""
        time.sleep(30)
        while self._running:
            try:
                now = datetime.now().astimezone()
                self._check_important_emails()
                self._check_calendar_events(now)
                self._check_script_triggers()
            except Exception as e:
                print(f"Error in background loop: {e}")
            print("running loop")
            time.sleep(60)

    def _check_important_emails(self):
        """Polls email and ensures important emails are only alerted once using an append-only log."""
        for account in ACCOUNTS:
            try:
                log_dir = Path(__file__).parent / "logs"
                log_dir.mkdir(parents=True, exist_ok=True)
                
                notified_file = log_dir / "notified_important.txt"
                if not notified_file.exists():
                    notified_file.write_text("", encoding="utf-8")
                
                # Load already-notified IDs into a set
                notified_ids = {
                    line.strip() for line in notified_file.read_text(encoding="utf-8").splitlines() 
                    if line.strip()
                }

                res = search_emails(
                    query="in:inbox is:unread newer_than:7d -category:promotions -category:social",
                    max_results=50,
                    account_type=account
                )
                
                fetched_messages = res.get("messages", [])

                for msg in fetched_messages:
                    msg_id = msg.get("id")
                    if not msg_id or msg_id in notified_ids:
                        continue
                    
                    sender = msg.get("from", "Unknown")
                    subject = msg.get("subject", "(No subject)")
                    snippet = msg.get("snippet", "")

                    # Check importance via fast LLM tier
                    if is_email_important(sender, subject, snippet):
                        # Immediately record ID to prevent duplicate alerts on next loop
                        with open(notified_file, "a", encoding="utf-8") as f:
                            f.write(f"{msg_id}\n")
                        
                        notified_ids.add(msg_id)
                        
                        self.proactiveAlertReady.emit(
                            f"Important unread email on {account} from '{sender}' "
                            f"with subject '{subject}'. Preview: {snippet}. "
                            f"Notify the user concisely and offer to read or draft a reply."
                        )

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

    def __init__(self, speaker):
        super().__init__()
        self.speaker = speaker
        self.history = load_history(turns=10)
        self._turn = 0 
        self._lock = threading.Lock() 
        speaker.textReady.connect(self.replyReady.emit)
        speaker.levelChanged.connect(self.levelChanged.emit)
        self._proactiveTrigger.connect(self._handle_proactive_event)
        threading.Thread(target=lambda: chat([{"role": "user", "content": "hi"}], tier="fast", max_tokens=5), daemon=True).start()

    def trigger_proactive_alert(self, event_description: str):
        """Safe to call from background daemon thread at any time."""
        self._proactiveTrigger.emit(event_description)

    @pyqtSlot(str)
    def _handle_proactive_event(self, event_description: str):
        if self.speaker._busy:
            return
        reply_text = proactive_turn(event_description, self.history)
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

    def _remember(self, user_prompt, answer):
        messages = [{"role": "user", "content": user_prompt}]
        if answer is not None:
            messages.append({"role": "assistant", "content": answer})
        chat_log_write({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "messages": messages})
        self.history = (self.history + messages)[-20:]

    def _work(self, user_prompt, turn, speech_gen):
        is_stale = lambda: turn != self._turn
        threading.Thread(target=remember_from_conversation,
                        args=(user_prompt, list(self.history[-4:])), daemon=True).start()
        with self._lock:
            if is_stale():
                self._remember(user_prompt, None)
                return
            try:
                answer = reply(user_prompt, self.history,
                            memory_text=memory_context(user_prompt), cancelled=is_stale)
            except Exception as e:
                answer = f"Error: {e}"
            self._remember(user_prompt, answer)
        if answer is not None and not is_stale():
            self.speaker.speak(answer, show_text=answer, generation=speech_gen)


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