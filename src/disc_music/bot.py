import socketio, discord, yt_dlp, asyncio, time, uuid, os
from dotenv import load_dotenv
from discord.ext import commands
from threading import Thread, Lock
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

TOKEN = None
VOICE_CHANNEL_ID = None
load_dotenv()
API_HOST = os.getenv("DISC_MUSIC_HOST", "127.0.0.1")
API_PORT = os.getenv("DISC_MUSIC_PORT", "5000")
SIO_URL = f"http://{API_HOST}:{API_PORT}"

intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True
voice_client = None
voice_connect_lock = asyncio.Lock()

desired_volume = 0.5

bot = commands.Bot(command_prefix="!", intents=intents)
_bot_thread = None

CACHE_DIR = Path(os.getenv("DISC_MUSIC_CACHE_DIR", Path.cwd() / "cache"))
CACHE_DIR.mkdir(parents=True, exist_ok=True)

tracks = []
tracks_lock = Lock()
executor = ThreadPoolExecutor(max_workers=2)

# Playback control flags
REPEAT_CURRENT = False
LAST_PLAYED = None
CURRENT_TRACK_ID = None
CURRENT_PLAY_ID = None

def _run_bot():
    bot.run(TOKEN)

@bot.event
async def on_ready():
    print(f'{bot.user} connected!')
    try:
        sio.emit("bot_status", {"online": True})
    except Exception:
        pass

@bot.event
async def on_disconnect():
    try:
        sio.emit("bot_status", {"online": False})
    except Exception:
        pass

def run_coro_safe(coro):
    if bot.loop and not bot.loop.is_closed():
        return asyncio.run_coroutine_threadsafe(coro, bot.loop)

def download_track(link: str):
    base_opts = {
        "quiet": True,
        "no_warnings": True,
        "default_search": "auto",
        "noplaylist": True,
        "ignoreconfig": True,
        "outtmpl": str(CACHE_DIR / "%(id)s.%(ext)s"),
    }

    selected_webm_format = None
    try:
        probe_opts = {
            "quiet": True,
            "no_warnings": True,
            "default_search": "auto",
            "noplaylist": True,
            "ignoreconfig": True,
        }
        with yt_dlp.YoutubeDL(probe_opts) as ydl:
            info = ydl.extract_info(link, download=False)
            if "entries" in info:
                info = info["entries"][0]

            formats = info.get("formats", [])
            webm_audio_only = [
                f for f in formats
                if f.get("format_id")
                and f.get("ext") == "webm"
                and f.get("acodec") not in (None, "none")
                and f.get("vcodec") in (None, "none")
            ]
            webm_with_audio = [
                f for f in formats
                if f.get("format_id")
                and f.get("ext") == "webm"
                and f.get("acodec") not in (None, "none")
            ]

            candidates = webm_audio_only or webm_with_audio
            if candidates:
                candidates.sort(
                    key=lambda f: (
                        f.get("abr") or 0,
                        f.get("tbr") or 0,
                        f.get("asr") or 0,
                    ),
                    reverse=True,
                )
                selected_webm_format = candidates[0].get("format_id")
    except Exception as e:
        print(f"[yt] format probe failed: {e}")

    format_candidates = [f for f in [selected_webm_format, "bestaudio[ext=webm]", "best[ext=webm]"] if f]

    for fmt in format_candidates:
        ydl_opts = {**base_opts, "format": fmt}
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(link, download=True)
                if "entries" in info:
                    info = info["entries"][0]
                filepath = info.get("requested_downloads", [{}])[0].get("filepath")
                if not filepath:
                    filepath = ydl.prepare_filename(info)
                title = info.get("title", str(link))
                return {"id": str(uuid.uuid4()), "title": title, "filepath": filepath}
        except yt_dlp.utils.DownloadError as e:
            # Retry with a broader selector only for unavailable format errors.
            if "Requested format is not available" in str(e):
                continue
            print(f"Download error: {e}")
            return None
        except Exception as e:
            print(f"Download error: {e}")
            return None

    print("Download error: requested WebM format unavailable after fallback attempts")
    return None

def emit_tracks_update():
    with tracks_lock:
        payload = [
            {"id": item["id"], "title": item["title"]}
            for item in tracks
        ]
    try:
        sio.emit("bot_tracks_update", {"tracks": payload})
    except Exception as e:
        print(f"Emit error: {e}")

def _get_track_by_id(track_id: str):
    if not track_id:
        return None
    with tracks_lock:
        for item in tracks:
            if item.get("id") == track_id:
                return item
    return None

async def _make_source(filepath: str, is_url: bool):
    ffmpeg_opts = {"options": "-vn -loglevel error -hide_banner -nostdin"}
    if is_url:
        ffmpeg_opts["before_options"] = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5"
    return discord.FFmpegPCMAudio(filepath, **ffmpeg_opts)

async def ensure_voice_connected():
    global voice_client
    async with voice_connect_lock:
        channel = bot.get_channel(VOICE_CHANNEL_ID)
        if not channel or not isinstance(channel, discord.VoiceChannel):
            print("Couldn't find voice channel!")
            return

        guild = channel.guild
        last_exc = None
        for attempt in range(1, 4):
            try:
                existing = guild.voice_client
                if existing and existing.is_connected():
                    voice_client = existing
                    if voice_client.channel.id != channel.id:
                        await voice_client.move_to(channel)
                    return

                # Cleanup stale reference before a fresh connect attempt.
                if existing:
                    try:
                        await existing.disconnect(force=True)
                    except Exception:
                        pass
                    await asyncio.sleep(0.35)

                # reconnect=False prevents discord.py from retrying indefinitely when
                # the voice websocket handshake fails (e.g. close 4017).
                voice_client = await channel.connect(timeout=20.0, reconnect=False)
                return
            except discord.errors.ConnectionClosed as e:
                last_exc = e
                voice_client = None
                print(f"[voice] websocket closed during connect (attempt {attempt}/3): code={getattr(e, 'code', None)}")
            except asyncio.TimeoutError as e:
                last_exc = e
                voice_client = None
                print(f"[voice] connect timeout (attempt {attempt}/3)")
            except Exception as e:
                last_exc = e
                voice_client = None
                print(f"[voice] connect failed (attempt {attempt}/3): {e}")

            if attempt < 3:
                await asyncio.sleep(0.8 * attempt)

        raise last_exc if last_exc else RuntimeError("Voice connect failed")

async def play_track(track: dict):
    global LAST_PLAYED, CURRENT_TRACK_ID, CURRENT_PLAY_ID
    if not track:
        return

    try:
        await ensure_voice_connected()
    except Exception:
        return
    if not voice_client:
        return

    # Invalidate any pending after() from previous playback.
    play_id = str(uuid.uuid4())
    CURRENT_PLAY_ID = play_id
    CURRENT_TRACK_ID = track.get("id")
    LAST_PLAYED = track

    if voice_client.is_playing() or (hasattr(voice_client, "is_paused") and voice_client.is_paused()):
        try:
            voice_client.stop()
        except Exception:
            pass

    filepath = track.get("filepath")
    if not filepath:
        return
    is_url = isinstance(filepath, str) and filepath.startswith(("http://", "https://"))
    try:
        source = await _make_source(filepath, is_url)
    except Exception as e:
        print(f"FFmpeg source error: {e}")
        return
    source = discord.PCMVolumeTransformer(source, volume=desired_volume)

    def _after(err, _play_id=play_id):
        global REPEAT_CURRENT, LAST_PLAYED, CURRENT_PLAY_ID
        if err:
            print(f"Playback error: {err}")
        try:
            # Ignore callbacks from old playbacks.
            if _play_id != CURRENT_PLAY_ID:
                return
            if REPEAT_CURRENT and LAST_PLAYED and bot.loop and not bot.loop.is_closed():
                bot.loop.call_soon_threadsafe(asyncio.create_task, play_track(LAST_PLAYED))
        except Exception as e2:
            print(f"after error: {e2}")

    try:
        voice_client.play(source, after=_after)
        print(f"Playing: {track.get('title')}")
    except Exception as e:
        print(f"play failed: {e}")

async def stop_playback(disconnect: bool = False):
    global LAST_PLAYED, CURRENT_TRACK_ID, CURRENT_PLAY_ID
    # Invalidate after() and stop current audio, but keep the track list.
    CURRENT_PLAY_ID = str(uuid.uuid4())
    CURRENT_TRACK_ID = None
    LAST_PLAYED = None
    if voice_client and (voice_client.is_playing() or voice_client.is_paused()):
        try:
            voice_client.stop()
        except Exception:
            pass
    if disconnect and voice_client and voice_client.channel:
        try:
            await voice_client.disconnect(force=False)
        except Exception as e:
            print(f"[voice] disconnect error: {e}")

async def pause_playback():
    if voice_client and voice_client.is_playing():
        voice_client.pause()

async def play_or_resume():
    try:
        await ensure_voice_connected()
    except Exception:
        return
    if not voice_client:
        return
    if hasattr(voice_client, "is_paused") and voice_client.is_paused():
        voice_client.resume()
        return
    if voice_client.is_playing():
        return
    # Do not auto-start anything; only resume if paused.
    return

sio = socketio.Client()

@sio.on("flask_start_bot")
def start_bot(data):
    if not data:
        return
    global TOKEN, VOICE_CHANNEL_ID, _bot_thread
    if _bot_thread and _bot_thread.is_alive():
        return
    TOKEN = data['bot_token']
    VOICE_CHANNEL_ID = int(data['voice_channel_id'])
    _bot_thread = Thread(target=_run_bot, daemon=True)
    _bot_thread.start()

@sio.on("flask_track_add")
def on_flask_track_add(data):
    if not data:
        return
    link = data.get("music_link")
    if not link:
        return
    def work():
        track = download_track(link)
        if track:
            with tracks_lock:
                tracks.append(track)
            emit_tracks_update()
    executor.submit(work)

@sio.on("flask_import_tracks")
def on_flask_import_tracks(data):
    _on_import_tracks(data)

def _on_import_tracks(data):
    imported_tracks = (data or {}).get("tracks", [])
    if not imported_tracks:
        return

    added = 0
    with tracks_lock:
        existing_titles = {str(item.get("title", "")).strip().lower() for item in tracks}
        seen_titles = set()
    with tracks_lock:
        for track in imported_tracks:
            filepath = track.get("filepath")
            if not filepath:
                continue
            title = track.get("title") or Path(filepath).stem
            title_key = str(title).strip().lower()
            if not title_key:
                continue
            if title_key in existing_titles or title_key in seen_titles:
                continue
            tracks.append({
                "id": str(uuid.uuid4()),
                "title": title,
                "filepath": filepath,
            })
            seen_titles.add(title_key)
            added += 1

    if added:
        emit_tracks_update()

@sio.on("flask_request_tracks")
def on_request_tracks():
    emit_tracks_update()

@sio.on("play")
def on_play():
    fut = run_coro_safe(play_or_resume())
    if fut: fut.add_done_callback(lambda f: f.exception())

@sio.on("pause")
def on_pause():
    fut = run_coro_safe(pause_playback())
    if fut: fut.add_done_callback(lambda f: f.exception())

@sio.on("flask_set_volume")
def on_flask_set_volume(data):
    global desired_volume, voice_client
    try:
        vol = int(data.get("volume", 50))
        vol = max(0, min(100, vol))
        desired_volume = vol / 100.0
        src = getattr(voice_client, "source", None)
        if src and hasattr(src, "volume"):
            src.volume = desired_volume
    except Exception as e:
        print(f"[volume] set failed: {e}")

@sio.on("flask_track_delete")
def on_track_delete(data):
    global LAST_PLAYED, CURRENT_TRACK_ID, CURRENT_PLAY_ID
    _id = (data or {}).get("id")
    if not _id:
        return
    removed = False
    with tracks_lock:
        new_list = []
        for itm in tracks:
            if itm.get("id") == _id:
                removed = True
                continue
            new_list.append(itm)
        tracks.clear()
        tracks.extend(new_list)

    if removed:
        if CURRENT_TRACK_ID == _id:
            CURRENT_PLAY_ID = str(uuid.uuid4())
            CURRENT_TRACK_ID = None
            LAST_PLAYED = None
            fut = run_coro_safe(stop_playback())
            if fut:
                fut.add_done_callback(lambda f: f.exception())
        emit_tracks_update()

@sio.on("flask_track_play")
def on_track_play(data):
    _id = (data or {}).get("id")
    if not _id:
        return
    track = _get_track_by_id(_id)
    if not track:
        return
    fut = run_coro_safe(play_track(track))
    if fut:
        fut.add_done_callback(lambda f: f.exception())

@sio.on("flask_set_repeat")
def on_set_repeat(data):
    global REPEAT_CURRENT
    REPEAT_CURRENT = bool((data or {}).get("repeat"))
    try:
        sio.emit("repeat_state", {"repeat": REPEAT_CURRENT})
    except Exception:
        pass

@sio.on("flask_disconnect_bot")
def on_disconnect_bot():
    global TOKEN, VOICE_CHANNEL_ID, _bot_thread
    fut = run_coro_safe(stop_playback(disconnect=True))
    if fut:
        fut.add_done_callback(lambda f: f.exception())
    # Close bot (logout)
    fut2 = run_coro_safe(bot.close())
    if fut2:
        fut2.add_done_callback(lambda f: f.exception())
    TOKEN = None
    VOICE_CHANNEL_ID = None
    _bot_thread = None

if __name__ == "__main__":
    for _ in range(120):
        try:
            sio.connect(SIO_URL, wait_timeout=5)
            break
        except Exception as e:
            print(f"[socketio] connect failed: {e}; retrying...")
            time.sleep(0.5)
    else:
        raise SystemExit(1)
    sio.wait()
