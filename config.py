# Telegram helper bot
import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN is not set in .env")

OWNER_ID = int(os.getenv("OWNER_ID", "0"))
DATABASE_PATH = os.getenv("DATABASE_PATH", "bot_data.db")

# Default settings for new users
DEFAULT_SETTINGS = {
    "time_after_nick": False,      # додавати [HH:MM] до імені
    "save_messages": True,         # зберігати вхідні повідомлення
}