import socketio, discord, yt_dlp, asyncio, time, uuid, os, audioop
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

# Repeat is implemented as layer loop for the "music" layer.

# ===== Multi-layer mixer (tracks) =====
FRAME_BYTES = 3840  # 20ms @ 48kHz, stereo, s16le
SAMPLE_WIDTH = 2

LAYER_KEYS = ("music", "amb1", "amb2", "sfx")
BACKGROUND_LAYERS = ("music", "amb1", "amb2")

layer_lock = Lock()
layer_volumes = {
    "music": 1.0,
    "amb1": 0.65,
    "amb2": 0.65,
    "sfx": 1.0,
}
layer_loops = {
    "music": False,
    "amb1": True,
    "amb2": True,
}
layer_sources = {
    "music": None,
    "amb1": None,
    "amb2": None,
}
sfx_sources = []

mixer_source = None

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

def _cleanup_source(src):
    try:
        if src and hasattr(src, "cleanup"):
            src.cleanup()
    except Exception:
        pass

def _make_ffmpeg_source(filepath: str, *, loop: bool = False):
    is_url = isinstance(filepath, str) and filepath.startswith(("http://", "https://"))
    before = []
    if loop and not is_url:
        before.append("-stream_loop -1")
    if is_url:
        before.append("-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5")
    before_options = " ".join(before) if before else None
    options = "-vn -loglevel error -hide_banner -nostdin"
    return discord.FFmpegPCMAudio(filepath, before_options=before_options, options=options)

def _build_layer_state_payload():
    with layer_lock:
        layers = {}
        for key in BACKGROUND_LAYERS:
            entry = layer_sources.get(key)
            layers[key] = {
                "playing": bool(entry and entry.get("source")),
                "id": entry.get("track_id") if entry else None,
                "title": entry.get("title") if entry else None,
                "volume": int(round(100 * float(layer_volumes.get(key, 1.0)))),
                "loop": bool(layer_loops.get(key, False)),
            }

        layers["sfx"] = {
            "playing": bool(sfx_sources),
            "count": len(sfx_sources),
            "volume": int(round(100 * float(layer_volumes.get("sfx", 1.0)))),
        }

    return {
        "master": int(round(100 * float(desired_volume))),
        "layers": layers,
    }

def emit_layer_state():
    try:
        sio.emit("bot_layer_state", _build_layer_state_payload())
    except Exception:
        pass

def emit_layer_state_threadsafe():
    try:
        if bot.loop and not bot.loop.is_closed():
            bot.loop.call_soon_threadsafe(emit_layer_state)
    except Exception:
        pass

class MixerSource(discord.AudioSource):
    def read(self) -> bytes:
        with layer_lock:
            bg = []
            for key in BACKGROUND_LAYERS:
                entry = layer_sources.get(key)
                src = entry.get("source") if entry else None
                if src:
                    bg.append((key, src, float(layer_volumes.get(key, 1.0))))
            sfx = [("sfx", entry.get("source"), float(layer_volumes.get("sfx", 1.0)), entry.get("id")) for entry in list(sfx_sources)]

        sources = [(k, src, vol, None) for (k, src, vol) in bg] + sfx
        if not sources:
            return b""  # ends playback when nothing is active

        mixed = b"\x00" * FRAME_BYTES
        ended = []

        for layer_key, src, vol, sfx_id in sources:
            if not src:
                ended.append((layer_key, src, sfx_id))
                continue
            try:
                frame = src.read()
            except Exception:
                frame = b""

            if not frame:
                ended.append((layer_key, src, sfx_id))
                continue
            if len(frame) < FRAME_BYTES:
                frame = frame.ljust(FRAME_BYTES, b"\x00")
                ended.append((layer_key, src, sfx_id))

            if vol != 1.0:
                try:
                    frame = audioop.mul(frame, SAMPLE_WIDTH, vol)
                except Exception:
                    pass

            try:
                mixed = audioop.add(mixed, frame, SAMPLE_WIDTH)
            except Exception:
                pass

        if desired_volume != 1.0:
            try:
                mixed = audioop.mul(mixed, SAMPLE_WIDTH, float(desired_volume))
            except Exception:
                pass

        if ended:
            changed = False
            with layer_lock:
                for layer_key, src, sfx_id in ended:
                    if layer_key == "sfx":
                        before_len = len(sfx_sources)
                        sfx_sources[:] = [e for e in sfx_sources if e.get("id") != sfx_id]
                        if len(sfx_sources) != before_len:
                            changed = True
                            _cleanup_source(src)
                        continue
                    entry = layer_sources.get(layer_key)
                    if entry and entry.get("source") is src:
                        layer_sources[layer_key] = None
                        changed = True
                        _cleanup_source(src)
            if changed:
                emit_layer_state_threadsafe()

        return mixed

    def is_opus(self) -> bool:
        return False

async def ensure_mixer_running():
    global mixer_source
    if not voice_client:
        return
    if hasattr(voice_client, "is_paused") and voice_client.is_paused():
        try:
            voice_client.resume()
        except Exception:
            pass
        return
    if voice_client.is_playing():
        if isinstance(getattr(voice_client, "source", None), MixerSource):
            return
        try:
            voice_client.stop()
        except Exception:
            pass

    mixer_source = MixerSource()
    try:
        voice_client.play(mixer_source)
    except Exception as e:
        print(f"[mixer] play failed: {e}")

async def layer_play(layer_key: str, track: dict):
    if layer_key not in LAYER_KEYS:
        return
    if not track:
        return
    filepath = track.get("filepath")
    if not filepath:
        return

    # Ensure connection first.
    try:
        await ensure_voice_connected()
    except Exception:
        return
    if not voice_client:
        return

    if layer_key == "sfx":
        src = _make_ffmpeg_source(filepath, loop=False)
        with layer_lock:
            sfx_sources.append({
                "id": str(uuid.uuid4()),
                "title": track.get("title"),
                "source": src,
            })
        await ensure_mixer_running()
        emit_layer_state_threadsafe()
        return

    loop = bool(layer_loops.get(layer_key, False))
    src = _make_ffmpeg_source(filepath, loop=loop)
    with layer_lock:
        old = layer_sources.get(layer_key)
        if old and old.get("source"):
            _cleanup_source(old.get("source"))
        layer_sources[layer_key] = {
            "track_id": track.get("id"),
            "title": track.get("title"),
            "filepath": filepath,
            "loop": loop,
            "source": src,
        }
    await ensure_mixer_running()
    emit_layer_state_threadsafe()

async def layer_stop(layer_key: str):
    if layer_key not in LAYER_KEYS:
        return
    changed = False
    with layer_lock:
        if layer_key == "sfx":
            if sfx_sources:
                for entry in sfx_sources:
                    _cleanup_source(entry.get("source"))
                sfx_sources.clear()
                changed = True
        else:
            entry = layer_sources.get(layer_key)
            if entry and entry.get("source"):
                _cleanup_source(entry.get("source"))
                layer_sources[layer_key] = None
                changed = True
    if changed:
        emit_layer_state_threadsafe()

async def set_layer_volume(layer_key: str, volume_0_100):
    if layer_key not in LAYER_KEYS:
        return
    try:
        v = int(volume_0_100)
    except Exception:
        v = 100
    v = max(0, min(100, v))
    with layer_lock:
        layer_volumes[layer_key] = v / 100.0
    emit_layer_state_threadsafe()

async def set_layer_loop(layer_key: str, enabled: bool):
    if layer_key not in BACKGROUND_LAYERS:
        return
    enabled = bool(enabled)
    restart = None
    with layer_lock:
        layer_loops[layer_key] = enabled
        entry = layer_sources.get(layer_key)
        if entry and entry.get("filepath"):
            restart = {
                "id": entry.get("track_id"),
                "title": entry.get("title"),
                "filepath": entry.get("filepath"),
            }

    if restart:
        await layer_play(layer_key, restart)
    else:
        emit_layer_state_threadsafe()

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

async def stop_playback(disconnect: bool = False):
    global mixer_source
    # Clear all mixer layers and stop the voice client.
    with layer_lock:
        for key in BACKGROUND_LAYERS:
            entry = layer_sources.get(key)
            if entry and entry.get("source"):
                _cleanup_source(entry.get("source"))
            layer_sources[key] = None

        for entry in sfx_sources:
            _cleanup_source(entry.get("source"))
        sfx_sources.clear()

    mixer_source = None
    emit_layer_state_threadsafe()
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
    global desired_volume
    try:
        vol = int(data.get("volume", 50))
        vol = max(0, min(100, vol))
        desired_volume = vol / 100.0
        emit_layer_state_threadsafe()
    except Exception as e:
        print(f"[volume] set failed: {e}")

@sio.on("flask_track_delete")
def on_track_delete(data):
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
        to_stop = []
        with layer_lock:
            for key in BACKGROUND_LAYERS:
                entry = layer_sources.get(key)
                if entry and entry.get("track_id") == _id:
                    to_stop.append(key)

        for key in to_stop:
            fut = run_coro_safe(layer_stop(key))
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
    fut = run_coro_safe(layer_play("music", track))
    if fut:
        fut.add_done_callback(lambda f: f.exception())

@sio.on("flask_set_repeat")
def on_set_repeat(data):
    enabled = bool((data or {}).get("repeat"))
    fut = run_coro_safe(set_layer_loop("music", enabled))
    if fut:
        fut.add_done_callback(lambda f: f.exception())
    try:
        sio.emit("repeat_state", {"repeat": enabled})
    except Exception:
        pass

@sio.on("flask_layer_play")
def on_flask_layer_play(data):
    layer_key = (data or {}).get("layer")
    track_id = (data or {}).get("id")
    if not layer_key or not track_id:
        return
    track = _get_track_by_id(track_id)
    if not track:
        return
    fut = run_coro_safe(layer_play(layer_key, track))
    if fut:
        fut.add_done_callback(lambda f: f.exception())

@sio.on("flask_layer_stop")
def on_flask_layer_stop(data):
    layer_key = (data or {}).get("layer")
    if not layer_key:
        return
    fut = run_coro_safe(layer_stop(layer_key))
    if fut:
        fut.add_done_callback(lambda f: f.exception())

@sio.on("flask_layer_set_volume")
def on_flask_layer_set_volume(data):
    layer_key = (data or {}).get("layer")
    volume = (data or {}).get("volume")
    if not layer_key:
        return
    fut = run_coro_safe(set_layer_volume(layer_key, volume))
    if fut:
        fut.add_done_callback(lambda f: f.exception())

@sio.on("flask_layer_set_loop")
def on_flask_layer_set_loop(data):
    layer_key = (data or {}).get("layer")
    enabled = bool((data or {}).get("loop"))
    if not layer_key:
        return
    fut = run_coro_safe(set_layer_loop(layer_key, enabled))
    if fut:
        fut.add_done_callback(lambda f: f.exception())

@sio.on("flask_request_layer_state")
def on_flask_request_layer_state():
    emit_layer_state_threadsafe()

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
