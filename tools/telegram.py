from telegram import Update
import os
import time
import asyncio
import requests
import edge_tts
import tempfile
from datetime import datetime
from telegram.ext import ApplicationBuilder, ContextTypes, MessageHandler, CommandHandler, filters 
import json
import re
from pathlib import Path
from core.config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, AVA_VAULT
from core.timeutil import today
from core.chat_loop import reply, strip_thinking, proactive_turn
from core.llm import chat

OUTPUT_DIR = Path(__file__).parent.parent / "skills" / "output"
NOTES_FILE = Path(__file__).parent.parent / "logs" / "telegram_notes.txt"
REMINDERS_FILE = Path(__file__).parent.parent / "logs" / "reminder.json"

_active_backend = None
_standalone_history: list[dict] = []

def load_reminders() -> list[dict]:
    if not REMINDERS_FILE.exists():
        return []
    try:
        return json.loads(REMINDERS_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []

def save_reminders(reminders: list[dict]):
    REMINDERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    REMINDERS_FILE.write_text(json.dumps(reminders, indent=2), encoding="utf-8")

async def set_reminder(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/remind"""
    raw_msg = (update.message.text or "").strip()
    cleaned_input = re.sub(r"^/remind(?:@\w+)?[\s,:-]*", "", raw_msg, flags=re.IGNORECASE).strip()

    if not cleaned_input:
        await update.message.reply_text("Tell me when and what to remind you, e.g. `/remind tmrw buy chicken`", parse_mode="Markdown")
        return
    
    now_dt = datetime.now().astimezone()
    prompt = (
        f"Current local date and time: {now_dt.strftime('%Y-%m-%d %H:%M:%S %Z (%A)')}.\n"
        "Extract the reminder time and task from the user's message.\n"
        "- If a date is given without a specific clock time (like 'tmrw' or 'next monday'), default to 09:00:00.\n"
        "- Return ONLY a valid JSON object with two keys:\n"
        '  "due_iso": "YYYY-MM-DD HH:MM:SS" (in the same local timezone as above),\n'
        '  "task": "clean reminder text"\n\n'
        f"User message: {cleaned_input}"
    )

    try:
        response = await asyncio.to_thread(
            chat, [{"role": "user", "content": prompt}], tier="fast"
        )

        reply_text = strip_thinking(response.choices[0].message.content or "")
        match = re.match(r"\{.*\}", reply_text, re.DOTALL)
        if not match:
            raise ValueError("Could not parse reminder time")

        parsed = json.loads(match.group(0))
        due_dt = datetime.strptime(parsed["due_iso"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=now_dt.tzinfo)
        task_text = parsed["task"].strip()

        reminders = load_reminders()
        reminders.append({
            "chat_id": update.effective_chat.id,
            "due_at": due_dt.timestamp(),
            "due_readable": due_dt.strftime("%a, %b %d at %I:%M %p"),
            "text": task_text
        })

        save_reminders(reminders)
        await update.message.reply_text(f"Got it—I'll remind you to **{task_text}** on {due_dt.strftime('%a, %b %d at %I:%M %p')}.",
            parse_mode="Markdown")
    except Exception as e:
        await update.message.reply_text(f"Couldn't set reminder: {e}")

VOICE = "en-US-AvaMultilingualNeural"

async def send_ava_voice_note(context, chat_id, text):
    """Generates an MP3 using edge-tts and sends it as a Telegram voice note."""
    # Create a temporary file for the mp3
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
        temp_path = tf.name

    try:
        # Synthesize audio using edge-tts
        communicate = edge_tts.Communicate(text, VOICE)
        await communicate.save(temp_path)

        # Send the file as a voice note via python-telegram-bot
        with open(temp_path, "rb") as audio_file:
            await context.bot.send_voice(
                chat_id=chat_id,
                voice=audio_file,
                caption="Reminder from A.V.A"
            )
    finally:
        # Clean up the temp file
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass

async def check_reminders_job(context: ContextTypes.DEFAULT_TYPE):
    now = time.time()
    reminders = load_reminders()
    remaining = []

    for r in reminders:
        if now >= r["due_at"]:
            event_desc = f"Reminder due for the user: {r['text']}"
            
            # Run A.V.A through her proactive chat loop
            response_text = await asyncio.to_thread(
                proactive_turn,
                event_description=event_desc,
                history=[],
                memory_text=""
            )
            
            if response_text:
                # Option A: Send as a voice note using your edge-tts function
                await send_ava_voice_note(context, r["chat_id"], response_text)
                
                # Option B: Send as a standard Telegram text message (uncomment if preferred)
                # await context.bot.send_message(chat_id=r["chat_id"], text=response_text, parse_mode="Markdown")
        else:
            remaining.append(r)

    if len(remaining) != len(reminders):
        save_reminders(remaining)

async def refine_obsidian_note(project_file: Path, project_name: str):
    """Reads an Obsidian note and uses the LLM tier to clean it up, 
    strictly preserving Markdown tables and formatting."""
    if not project_file.exists():
        return

    raw_content = project_file.read_text(encoding="utf-8")
    vault_dir = project_file.parent
    existing_notes = [p.stem for p in vault_dir.glob("*.md") if p.stem != project_name]
    
    bracketed_notes = ", ".join(f"[[{name}]]" for name in existing_notes) if existing_notes else "None"

    prompt = (
        "You are an Obsidian vault editor. Rewrite and organize the Markdown document below.\n\n"
        "STRICT RULES:\n"
        "1. TABLES: Keep all Markdown tables (`| col |`) intact. Add, update, or replace rows as requested by the new notes.\n"
        "2. WIKI-LINKS (MANDATORY): You MUST use double-bracket Obsidian links whenever any of these existing vault notes are mentioned or referenced anywhere in the text:\n"
        f"   Available links: {bracketed_notes}\n"
        "   - WRONG: 'inspired by the Arm-y sensor architecture'\n"
        "   - RIGHT: 'inspired by the [[Arm-y]] sensor architecture'\n"
        "3. OUTPUT: Return ONLY the raw Markdown starting with `#`. No code fences, no commentary.\n\n"
        f"Document to organize:\n{raw_content}"
    )

    try:
        response = await asyncio.to_thread(
            chat, [{"role": "user", "content": prompt}], tier="smart"
        )
        cleaned_markdown = strip_thinking(response.choices[0].message.content or "")

        if "```markdown" in cleaned_markdown:
            cleaned_markdown = cleaned_markdown.split("```markdown")[1].split("```")[0].strip()
        elif "```" in cleaned_markdown:
            cleaned_markdown = cleaned_markdown.split("```")[1].split("```")[0].strip()

        if cleaned_markdown.startswith("#"):
            project_file.write_text(cleaned_markdown, encoding="utf-8")
            
    except Exception as e:
        print(f"Failed to refine note {project_name}: {e}")

async def handle_text_note(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Send your note right after `/note`, e.g. `/note fix AVA boot animation`.")
        return

    note_content = " ".join(context.args).strip()

    # 1. Keep a raw backup log just in case
    NOTES_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(NOTES_FILE, "a", encoding="utf-8") as f:
        f.write(f"{note_content}\n")

    # 2. Check existing Obsidian notes so the LLM matches existing project names
    vault_dir = Path(AVA_VAULT)
    vault_dir.mkdir(parents=True, exist_ok=True)
    existing_notes = [p.stem for p in vault_dir.glob("*.md")]
    existing_str = ", ".join(existing_notes) if existing_notes else "None yet"

    prompt = (
    "You are an expert personal knowledge management assistant. "
    "Review the following raw note from Telegram and assign each item to a project or category. "
    f"Existing Obsidian notes in the vault: [{existing_str}]. "
    "Reuse an existing note name if the item belongs to it; otherwise create a concise new project/category name. "
    "Keep note descriptions short and punchy. "
    "Return strictly a JSON object where keys are note names and values are lists of clean bullet strings.\n\n"
    f"Raw Note:\n{note_content}"
    )

    try:
        # 3. Run synchronous LLM call off the async event loop
        response = await asyncio.to_thread(
            chat, [{"role": "user", "content": prompt}], tier="fast", max_tokens=1024
        )
        reply_text = strip_thinking(response.choices[0].message.content or "")

        if "```json" in reply_text:
            reply_text = reply_text.split("```json")[1].split("```")[0].strip()
        elif "```" in reply_text:
            reply_text = reply_text.split("```")[1].split("```")[0].strip()

        # Robust JSON extraction fallback using regex in case of minor model chat wrapper
        try:
            categorized_data = json.loads(reply_text)
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", reply_text, re.DOTALL)
            if match:
                categorized_data = json.loads(match.group(0))
            else:
                raise ValueError(f"No valid JSON object found in response: {reply_text}")

        updated_projects = []

        for project_name, note_list in categorized_data.items():
            if not note_list:
                continue
            safe_name = "".join(c for c in project_name if c.isalnum() or c in (" ", "_", "-")).strip()
            if not safe_name:
                continue

            project_file = vault_dir / f"{safe_name}.md"
            formatted_notes = "\n".join(f"- {str(note).lstrip('- ').strip()}" for note in note_list)

            if project_file.exists():
                existing_text = project_file.read_text(encoding="utf-8").rstrip()
                new_content = f"{existing_text}\n{formatted_notes}\n"
            else:
                new_content = f"# {safe_name}\n\n{formatted_notes}\n"

            project_file.write_text(new_content, encoding="utf-8")
            
            await refine_obsidian_note(project_file, safe_name)
            
            updated_projects.append(safe_name)

        if updated_projects:
            await update.message.reply_text(f"Sorted into Obsidian: {', '.join(updated_projects)}")
        else:
            await update.message.reply_text("Couldn't extract any notes to save.")

    except Exception as e:
        await update.message.reply_text(f"Saved to backup log, but Obsidian sort failed: {e}")

async def handle_voice_note(update: Update, context: ContextTypes.DEFAULT_TYPE):
    voice = update.message.voice
    file = await context.bot.get_file(voice.file_id)

    voice_dir = Path(__file__).parent.parent / "logs" / "VN"   
    voice_dir.mkdir(parents=True, exist_ok=True)

    file_path = voice_dir / f"VN_{voice.file_unique_id}.mp3"
    await file.download_to_drive(str(file_path))
    await update.message.reply_text(f"Voice note received and saved: {voice.duration}s")

async def handle_telegram_chat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_message = update.message.text
    if not user_message or user_message.startswith("/"):
        return

    chat_id = update.effective_chat.id
    await context.bot.send_chat_action(chat_id=chat_id, action="typing")

    history_ref = _active_backend.history if _active_backend else _standalone_history

    try:
        answer = await asyncio.to_thread(
            reply,
            user_prompt=user_message,
            history=history_ref,
            memory_text="",
            from_telegram=True,
        )

        if _active_backend:
            _active_backend._remember(user_message, answer)
        else:
            _standalone_history.append({"role": "user", "content": user_message})
            if answer is not None:
                _standalone_history.append({"role": "assistant", "content": answer})
            del _standalone_history[:-20]

        if answer:
            await update.message.reply_text(answer, parse_mode="Markdown")
    except Exception as e:
        await update.message.reply_text(f"Error talking to A.V.A core: {e}")

async def send_briefing(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.message.chat_id
    today_str = str(today())

    target_filename = f"morning_brief_{today_str}.png"
    latest_image = OUTPUT_DIR / target_filename

    if not latest_image.is_file():
        await update.message.reply_text(f"No morning brief generated for today ({today_str}) yet. Run A.V.A to fetch data.")
        return
    
    with open(latest_image, 'rb') as photo:
        await context.bot.send_photo(chat_id=chat_id, photo=photo, caption="Today's Morning Brief")

def push_briefing_to_telegram(image_path: str):
    """Directly sends the generated briefing image to your Telegram chat."""
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
    
    with open(image_path, "rb") as photo:
        response = requests.post(
            url,
            data={
                "chat_id": TELEGRAM_CHAT_ID,
                "caption": f"🗞️ Good morning! Here is your Daily Chronicle for {today()}."
            },
            files={"photo": photo}
        )
    
    if response.status_code == 200:
        print("Briefing pushed to Telegram successfully!")
    else:
        print(f"Failed to send Telegram brief: {response.text}")

def start_telegram(backend_instance = None):
    global _active_backend
    _active_backend = backend_instance

    app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(CommandHandler("briefing", send_briefing))
    app.add_handler(CommandHandler("note", handle_text_note))
    app.add_handler(MessageHandler(filters.VOICE, handle_voice_note))
    app.add_handler(MessageHandler(filters.Regex(r"^/remind\b"), set_reminder))
    
    # Catch regular text messages from Telegram and send them to app.py's backend
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_telegram_chat))

    app.job_queue.run_repeating(check_reminders_job, interval=30, first=5)

    print("Telegram running...")
    app.run_polling()