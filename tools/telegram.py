from telegram import Update
import asyncio
import requests
from telegram.ext import ApplicationBuilder, ContextTypes, MessageHandler, CommandHandler, filters 
import json
from pathlib import Path
from core.config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, AVA_VAULT
from core.timeutil import today
from core.chat_loop import reply, strip_thinking
from core.llm import chat

OUTPUT_DIR = Path(__file__).parent.parent / "skills" / "output"
NOTES_FILE = Path(__file__).parent.parent / "logs" / "telegram_notes.txt"

async def handle_text_note(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Use context.args to reliably grab text passed after /note
    if not context.args:
        await update.message.reply_text("Send your note right after `/note`, e.g. `/note fix AVA boot animation`.")
        return

    note_content = " ".join(context.args).strip()

    # 1. Keep a raw backup log just in case
    NOTES_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(NOTES_FILE, "a", encoding="utf-8") as f:
        f.write(f"{note_content}\n")

    # 2. Check existing Obsidian notes so the LLM matches existing project names
    AVA_VAULT.mkdir(parents=True, exist_ok=True)
    existing_notes = [p.stem for p in AVA_VAULT.glob("*.md")]
    existing_str = ", ".join(existing_notes) if existing_notes else "None yet"

    prompt = (
        "You are an expert personal knowledge management assistant. "
        "Review the following raw note from Telegram and assign each item to a project or category. "
        f"Existing Obsidian notes in the vault: [{existing_str}]. "
        "Reuse an existing note name if the item belongs to it; otherwise create a concise new project/category name. "
        "Return strictly a JSON object where keys are note names and values are lists of clean bullet strings.\n\n"
        f"Raw Note:\n{note_content}"
    )

    try:
        # 3. Run synchronous LLM call off the async event loop
        response = await asyncio.to_thread(
            chat, [{"role": "user", "content": prompt}], tier="fast"
        )
        reply_text = strip_thinking(response.choices[0].message.content or "")

        if "```json" in reply_text:
            reply_text = reply_text.split("```json")[1].split("```")[0].strip()
        elif "```" in reply_text:
            reply_text = reply_text.split("```")[1].split("```")[0].strip()

        categorized_data = json.loads(reply_text)
        updated_projects = []

        for project_name, note_list in categorized_data.items():
            if not note_list:
                continue
            safe_name = "".join(c for c in project_name if c.isalnum() or c in (" ", "_", "-")).strip()
            if not safe_name:
                continue

            project_file = AVA_VAULT / f"{safe_name}.md"
            formatted_notes = "\n".join(f"- {str(note).lstrip('- ').strip()}" for note in note_list)

            if project_file.exists():
                existing_text = project_file.read_text(encoding="utf-8").rstrip()
                new_content = f"{existing_text}\n{formatted_notes}\n"
            else:
                new_content = f"# {safe_name}\n\n{formatted_notes}\n"

            project_file.write_text(new_content, encoding="utf-8")
            updated_projects.append(safe_name)

        if updated_projects:
            await update.message.reply_text(f"Sorted into Obsidian: {', '.join(updated_projects)}")
        else:
            await update.message.reply_text("Couldn't extract any notes to save.")

    except json.JSONDecodeError:
        await update.message.reply_text("Saved to backup log, but failed to parse LLM JSON output.")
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

def start_telegram():
    app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(CommandHandler("briefing", send_briefing))
    app.add_handler(CommandHandler("note", handle_text_note))
    app.add_handler(MessageHandler(filters.VOICE, handle_voice_note))

    print("Telegram running...")
    app.run_polling()