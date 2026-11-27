import asyncio
import io
import os
import sys
import httpx
import discord
from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, MessageHandler, filters, ContextTypes

# Cargar variables de entorno desde .env
load_dotenv()

def require_env(name: str) -> str:
    val = os.getenv(name, "").strip()
    if not val:
        print(f"[ERROR] Falta la variable obligatoria en .env: {name}", file=sys.stderr)
        sys.exit(1)
    return val

# --- CONFIGURACION ---
TG_TOKEN = require_env("TG_TOKEN")
TG_MY_USER_ID = int(require_env("TG_MY_USER_ID"))

DISCORD_BOT_TOKEN = require_env("DISCORD_BOT_TOKEN")
DISCORD_CHANNEL_ID = int(require_env("DISCORD_CHANNEL_ID"))

WEBHOOK_DEFAULT = require_env("DISCORD_WEBHOOK_DEFAULT")
WEBHOOK_ROUTES = {
    "#utp": os.getenv("DISCORD_WEBHOOK_UTP", "").strip() or WEBHOOK_DEFAULT,
    "#dev": os.getenv("DISCORD_WEBHOOK_DEV", "").strip() or WEBHOOK_DEFAULT,
    "#codigo": os.getenv("DISCORD_WEBHOOK_DEV", "").strip() or WEBHOOK_DEFAULT,
}

# Limites oficiales de cada API
DISCORD_MAX_UPLOAD = 10 * 1024 * 1024   # 10 MB sin Server Boost
TG_MAX_DOWNLOAD = 20 * 1024 * 1024      # 20 MB descarga Bot API estandar
TG_MAX_UPLOAD = 50 * 1024 * 1024        # 50 MB subida Bot API estandar
DISCORD_MAX_TEXT = 2000
TG_MAX_TEXT = 4096
TG_MAX_CAPTION = 1024


def resolve_webhook(text: str) -> tuple[str, str]:
    """Devuelve (webhook_url, ruta_usada) segun el primer hashtag coincidente."""
    lower_text = text.lower()
    for tag, url in WEBHOOK_ROUTES.items():
        if tag in lower_text:
            return url, tag
    return WEBHOOK_DEFAULT, "default"


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 15] + "\n[...recortado]"


# --- 1. FLUJO: TELEGRAM -> DISCORD (Via Webhooks + Enrutamiento) ---
async def tg_to_discord(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    # Seguridad: ignorar cualquier mensaje que no provenga de tu usuario
    if not update.effective_user or update.effective_user.id != TG_MY_USER_ID:
        return

    msg = update.effective_message
    if not msg:
        return

    texto = (msg.text or msg.caption or "").strip()
    webhook_url, ruta = resolve_webhook(texto)

    archivo_tg = None
    nombre_archivo = "archivo_telegram"
    file_size = 0

    if msg.document:
        file_size = msg.document.file_size or 0
        if file_size > DISCORD_MAX_UPLOAD:
            await msg.reply_text(
                f"Archivo omitido ({file_size / (1024*1024):.1f} MB): "
                "supera los 10 MB permitidos por Discord sin Boost. "
                "Mantenlo en tu canal privado de Telegram."
            )
            return
        if file_size > TG_MAX_DOWNLOAD:
            await msg.reply_text("El archivo supera el limite de descarga de 20 MB de la Bot API.")
            return
        archivo_tg = await msg.document.get_file()
        nombre_archivo = msg.document.file_name or f"documento_{msg.message_id}"

    elif msg.photo:
        foto = msg.photo[-1]  # Maxima resolucion
        file_size = foto.file_size or 0
        if file_size > DISCORD_MAX_UPLOAD:
            await msg.reply_text("La imagen supera el limite de 10 MB de Discord.")
            return
        archivo_tg = await foto.get_file()
        nombre_archivo = f"foto_{msg.message_id}.jpg"

    elif msg.voice:
        file_size = msg.voice.file_size or 0
        if file_size > DISCORD_MAX_UPLOAD:
            await msg.reply_text("La nota de voz supera los 10 MB de Discord.")
            return
        archivo_tg = await msg.voice.get_file()
        nombre_archivo = f"nota_voz_{msg.message_id}.ogg"

    elif msg.audio:
        file_size = msg.audio.file_size or 0
        if file_size > DISCORD_MAX_UPLOAD:
            await msg.reply_text("El audio supera los 10 MB de Discord.")
            return
        archivo_tg = await msg.audio.get_file()
        nombre_archivo = msg.audio.file_name or f"audio_{msg.message_id}.mp3"

    async with httpx.AsyncClient(timeout=45.0) as client:
        if archivo_tg:
            buffer = io.BytesIO()
            await archivo_tg.download_to_memory(buffer)
            buffer.seek(0)

            # Corregido: siempre recortar caption a 2000 caracteres tambien con archivos
            data = {"content": truncate(texto, DISCORD_MAX_TEXT)} if texto else {}
            files = {"file": (nombre_archivo, buffer)}
            resp = await client.post(webhook_url, data=data, files=files)
        else:
            if not texto:
                return
            resp = await client.post(
                webhook_url,
                json={"content": truncate(texto, DISCORD_MAX_TEXT)},
            )

        if resp.status_code in (200, 204):
            if ruta != "default":
                await msg.reply_text(f"Enviado a Discord (ruta {ruta}).")
        else:
            await msg.reply_text(f"Error enviando a Discord (HTTP {resp.status_code}).")


# --- 2. FLUJO: DISCORD -> TELEGRAM (Via Bot API REST) ---
intents = discord.Intents.default()
intents.message_content = True
discord_client = discord.Client(intents=intents)


@discord_client.event
async def on_ready():
    print(f"[OK] Discord conectado como {discord_client.user}")


@discord_client.event
async def on_message(message: discord.Message):
    # Prevenir bucles infinitos ignorando bots y webhooks
    if message.author.bot or message.webhook_id is not None:
        return

    # Escuchar solo en el canal #puente-telegram
    if message.channel.id != DISCORD_CHANNEL_ID:
        return

    tg_api_base = f"https://api.telegram.org/bot{TG_TOKEN}"
    texto = (message.content or "").strip()

    async with httpx.AsyncClient(timeout=45.0) as client:
        if message.attachments:
            for idx, att in enumerate(message.attachments):
                if att.size > TG_MAX_UPLOAD:
                    await message.channel.send(
                        f"Omitido `{att.filename}`: supera el limite de 50 MB de Telegram Bot API."
                    )
                    continue

                file_bytes = await att.read()
                caption = truncate(texto, TG_MAX_CAPTION) if (idx == 0 and texto) else ""

                files = {"document": (att.filename, io.BytesIO(file_bytes))}
                data = {"chat_id": TG_MY_USER_ID, "caption": caption}
                resp = await client.post(f"{tg_api_base}/sendDocument", data=data, files=files)
                if resp.status_code != 200:
                    await message.channel.send(
                        f"Error reenviando `{att.filename}` a Telegram (HTTP {resp.status_code})."
                    )
        elif texto:
            resp = await client.post(
                f"{tg_api_base}/sendMessage",
                json={"chat_id": TG_MY_USER_ID, "text": truncate(texto, TG_MAX_TEXT)},
            )
            if resp.status_code != 200:
                await message.channel.send(f"Error enviando texto a Telegram (HTTP {resp.status_code}).")


# --- 3. EJECUCION CONJUNTA CON CIERRE LIMPIO ---
async def main() -> None:
    tg_app = Application.builder().token(TG_TOKEN).build()
    tg_app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, tg_to_discord))

    await tg_app.initialize()
    await tg_app.start()
    await tg_app.updater.start_polling(drop_pending_updates=True)
    print("[OK] Telegram escuchando (polling activo).")

    try:
        await discord_client.start(DISCORD_BOT_TOKEN)
    except (KeyboardInterrupt, asyncio.CancelledError):
        print("\n[INFO] Deteniendo puente...")
    finally:
        if not discord_client.is_closed():
            await discord_client.close()
        await tg_app.updater.stop()
        await tg_app.stop()
        await tg_app.shutdown()
        print("[OK] Puente cerrado limpiamente.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
