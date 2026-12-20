"""
TELEGRAM VIDEO HOST (Python / Pyrogram MTProto) - badi files (2 GB tak) support
------------------------------------------------------------------------------
Bot ko Video / Document / Audio bhejo -> bot turant Stream / Download / Watch links
deta hai (HTTP Range 206 support). Koi channel / database nahi chahiye.
Links HMAC-SHA256 se signed hain.

Environment variables (Render Dashboard mein daalo):
  API_ID, API_HASH   -> https://my.telegram.org se
  BOT_TOKEN          -> @BotFather se
  BASE_URL           -> (optional) https://tumhara-app.onrender.com
  ALLOWED_USERS      -> (optional) "123,456" comma separated user IDs
  CHANNEL_URL        -> (optional) join-channel button link
"""
import asyncio
import base64
import hashlib
import hmac
import html
import logging
import mimetypes
import os
import re
import sys
import time
from urllib.parse import quote

from aiohttp import web
from pyrogram import Client, filters, idle
from pyrogram.handlers import MessageHandler
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("tghost")


# ------------------------------ CONFIG ---------------------------------------
def env(name: str, required: bool = True, default: str = "") -> str:
    v = os.environ.get(name, default).strip()
    if required and not v:
        sys.exit(f"ERROR: environment variable {name} set nahi hai.")
    return v


API_ID = int(env("API_ID"))
API_HASH = env("API_HASH")
BOT_TOKEN = env("BOT_TOKEN")
PORT = int(os.environ.get("PORT", "8080"))
BASE_URL = (env("BASE_URL", False) or env("RENDER_EXTERNAL_URL", False)).rstrip("/")
CHANNEL_URL = env("CHANNEL_URL", False, "https://t.me/CARTOONFUNNY04")
ALLOWED_USERS = {int(x) for x in env("ALLOWED_USERS", False).split(",") if x.strip()}

SECRET = hashlib.sha256(("tg-host|" + BOT_TOKEN).encode()).digest()
CHUNK = 1024 * 1024  # Pyrogram stream_media 1 MB chunks deta hai

app: Client = None  # main() mein bana


# ------------------------------ HELPERS --------------------------------------
def sign(fid: str, size: int) -> str:
    return hmac.new(SECRET, f"{fid}|{size}".encode(), hashlib.sha256).hexdigest()[:16]


def b64u(t: str) -> str:
    return base64.urlsafe_b64encode(t.encode()).decode().rstrip("=")


def b64u_dec(t: str) -> str:
    try:
        return base64.urlsafe_b64decode(t + "=" * (-len(t) % 4)).decode()
    except Exception:
        return ""


def human_size(b: int) -> str:
    n = float(b)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.2f} {u}"
        n /= 1024


def safe_name(n: str) -> str:
    return re.sub(r'[\x00-\x1f\x7f"\\/:*?<>|]+', "_", n or "").strip()


MEDIA_ATTRS = ("video", "document", "audio", "animation", "voice", "video_note")
DEFAULT_NAMES = {"video": "video.mp4", "animation": "animation.mp4", "audio": "audio.mp3",
                 "voice": "voice.ogg", "video_note": "video_note.mp4", "document": "file"}


def media_info(msg):
    for kind in MEDIA_ATTRS:
        m = getattr(msg, kind, None)
        if m:
            break
    else:
        return None
    name = safe_name(getattr(m, "file_name", None) or "") or DEFAULT_NAMES[kind]
    mime = getattr(m, "mime_type", None) or mimetypes.guess_type(name)[0] or "application/octet-stream"
    if "." not in name:
        name += mimetypes.guess_extension(mime) or ""
    return {"fid": m.file_id, "name": name, "size": int(m.file_size or 0), "mime": mime}


def base_url(request=None) -> str:
    if BASE_URL:
        return BASE_URL
    if request is not None:
        proto = request.headers.get("X-Forwarded-Proto", request.scheme)
        return f"{proto}://{request.host}"
    return ""


def link(kind: str, fid: str, size: int, name: str, request=None) -> str:
    return f"{base_url(request)}/{kind}/{b64u(fid)}/{size}/{sign(fid, size)}/{quote(name)}"


def parse(request):
    """URL se fid/size/name nikalo aur signature verify karo."""
    fid = b64u_dec(request.match_info["fid"])
    try:
        size = int(request.match_info["size"])
    except ValueError:
        raise web.HTTPNotFound()
    if not fid or not hmac.compare_digest(sign(fid, size), request.match_info["sig"].lower()):
        raise web.HTTPForbidden(text="Invalid signature")
    name = safe_name(request.match_info.get("name", "")) or "video.mp4"
    return fid, size, name, mimetypes.guess_type(name)[0] or "application/octet-stream"


# ------------------------------ WEB ------------------------------------------
async def serve(request: web.Request, download: bool) -> web.StreamResponse:
    fid, size, name, mime = parse(request)
    if size <= 0:
        raise web.HTTPBadGateway(text="Unknown file size")

    start, end, partial = 0, size - 1, False
    rh = request.headers.get("Range", "")
    m = re.match(r"^bytes=(\d*)-(\d*)", rh, re.I)
    if m and (m.group(1) or m.group(2)):
        if not m.group(1):
            start = max(0, size - int(m.group(2)))
        else:
            start = int(m.group(1))
            if m.group(2):
                end = min(int(m.group(2)), size - 1)
        if start >= size or start > end:
            return web.Response(status=416, headers={"Content-Range": f"bytes */{size}"})
        partial = True
    length = end - start + 1

    ascii_name = re.sub(r"[^\x20-\x7e]", "_", name)
    headers = {
        "Content-Type": mime,
        "Accept-Ranges": "bytes",
        "Content-Length": str(length),
        "Content-Disposition": f'{"attachment" if download else "inline"}; '
                               f'filename="{ascii_name}"; filename*=UTF-8\'\'{quote(name)}',
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Expose-Headers": "Content-Range, Content-Length, Accept-Ranges",
        "Cache-Control": "public, max-age=86400",
    }
    if partial:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"

    resp = web.StreamResponse(status=206 if partial else 200, headers=headers)
    await resp.prepare(request)
    if request.method == "HEAD":
        return resp

    skip = start % CHUNK
    remain = length
    try:
        async for chunk in app.stream_media(fid, offset=start // CHUNK):
            if skip:
                chunk = chunk[skip:]
                skip = 0
            if len(chunk) > remain:
                chunk = chunk[:remain]
            await resp.write(chunk)
            remain -= len(chunk)
            if remain <= 0:
                break
        await resp.write_eof()
    except (ConnectionResetError, ConnectionError):
        pass  # player ne connection band kiya (seek / close) - normal hai
    except Exception as e:  # noqa
        log.warning("stream error: %s", e)
    return resp


async def h_stream(request):
    return await serve(request, False)


async def h_dl(request):
    return await serve(request, True)


async def h_watch(request: web.Request):
    fid, size, name, mime = parse(request)
    stream = link("stream", fid, size, name, request)
    dl = link("dl", fid, size, name, request)
    sz = human_size(size)
    is_audio = mime.startswith("audio/")
    tag = "audio" if is_audio else "video"
    page = f"""<!DOCTYPE html><html><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(name)}</title>
<style>body{{margin:0;background:#050811;color:#f8fafc;font-family:system-ui,sans-serif;display:flex;justify-content:center;padding:20px}}
.card{{width:100%;max-width:960px;background:#0d1526;border:1px solid #243556;border-radius:16px;padding:20px}}
h1{{font-size:19px;margin:0 0 6px;word-break:break-all}}.meta{{color:#94a3b8;font-size:14px;margin-bottom:14px}}
video{{width:100%;aspect-ratio:16/9;background:#000;border-radius:12px;margin-bottom:16px}}audio{{width:100%;margin-bottom:16px}}
.actions{{display:flex;flex-wrap:wrap;gap:12px}}
.btn{{flex:1;min-width:180px;text-align:center;padding:12px 16px;border-radius:10px;font-weight:700;font-size:15px;text-decoration:none;border:0;cursor:pointer}}
.dl{{background:#10b981;color:#04130d}}.cp{{background:#24A1DE;color:#fff}}</style></head><body><div class="card">
<h1>{html.escape(name)}</h1><div class="meta">Size: {sz}</div>
<{tag} controls autoplay preload="metadata" src="{html.escape(stream)}"></{tag}>
<div class="actions"><a class="btn dl" href="{html.escape(dl)}">Download ({sz})</a>
<button class="btn cp" onclick="navigator.clipboard.writeText({html.escape(repr(stream))});this.textContent='Copied!'">Copy Stream Link</button>
</div></div></body></html>"""
    return web.Response(text=page, content_type="text/html")


async def h_root(request):
    me = await app.get_me()
    return web.Response(
        text=f"<h2>Telegram Video Host LIVE</h2><p>Bot: @{me.username}</p>"
             f"<p>Bot ko video/file bhejo, links mil jayenge.</p>",
        content_type="text/html")


async def h_health(request):
    return web.Response(text="ok")


def make_web() -> web.Application:
    w = web.Application()
    w.add_routes([
        web.get("/", h_root),
        web.get("/health", h_health),
        web.route("*", "/stream/{fid}/{size}/{sig}/{name:.*}", h_stream),
        web.route("*", "/dl/{fid}/{size}/{sig}/{name:.*}", h_dl),
        web.get("/watch/{fid}/{size}/{sig}/{name:.*}", h_watch),
    ])
    return w


# ------------------------------ BOT ------------------------------------------
async def on_start(client, message):
    await message.reply_text(
        "🚀 <b>Telegram Video Host LIVE hai!</b>\n\n"
        "Koi bhi <b>Video / Document / Audio</b> bhejo (2 GB tak) aur main dunga:\n"
        "• 🚀 Direct Stream Link\n• 📥 Direct Download Link\n• ▶️ Watch Online Player",
        parse_mode=__import__("pyrogram").enums.ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📢 Join Channel", url=CHANNEL_URL)]]),
    )


async def on_media(client, message):
    from pyrogram.enums import ParseMode
    uid = message.from_user.id if message.from_user else 0
    if ALLOWED_USERS and uid not in ALLOWED_USERS:
        await message.reply_text("⛔ Aapka Telegram ID allowed list mein nahi hai.")
        return
    info = media_info(message)
    if not info or info["size"] <= 0:
        await message.reply_text("❌ Is file ka link nahi ban sakta.")
        return
    fid, size, name = info["fid"], info["size"], info["name"]
    stream = link("stream", fid, size, name)
    dl = link("dl", fid, size, name)
    watch = link("watch", fid, size, name)
    text = (f"✅ <b>Aapki file ready hai!</b>\n\n"
            f"🎬 <b>Name:</b> <code>{html.escape(name)}</code>\n"
            f"📦 <b>Size:</b> <code>{human_size(size)}</code>\n\n"
            f"🚀 <b>Stream Link:</b>\n<code>{html.escape(stream)}</code>\n\n"
            f"📥 <b>Download Link:</b>\n<code>{html.escape(dl)}</code>")
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("▶️ Watch Online", url=watch),
                                InlineKeyboardButton("📥 Download", url=dl)]])
    await message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=kb,
                             disable_web_page_preview=True, quote=True)


# ------------------------------ MAIN -----------------------------------------
async def main():
    global app
    app = Client("tghost", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN,
                 in_memory=True, workers=8)
    app.add_handler(MessageHandler(on_start, filters.private & filters.command(["start", "help"])))
    app.add_handler(MessageHandler(
        on_media,
        filters.private & (filters.video | filters.document | filters.audio
                           | filters.animation | filters.voice)))
    await app.start()
    runner = web.AppRunner(make_web())
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    log.info("Live on port %s", PORT)
    await idle()
    await runner.cleanup()
    await app.stop()


if __name__ == "__main__":
    asyncio.run(main())
