import asyncio
import os
import re
import traceback

import discord
from discord.ext import commands

# --- Linux/Railway環境で libopus を自動ロードさせる設定 ---
if not discord.opus.is_loaded():
    opus_libs = ['libopus.so.0', 'libopus.so', 'libopus-0.dll', 'opus.dll', 'opus']
    for lib in opus_libs:
        try:
            discord.opus.load_opus(lib)
            print(f"Opus loaded successfully using: {lib}")
            break
        except OSError:
            continue

# --- コマンド接頭辞（プレフィックス）の設定 ---
# 元のBot（!）と被らないように 'r!' に設定しています
COMMAND_PREFIX = 'r!'

# =========================================================
# ★Dropboxの直リンク（raw=1）を設定した音源リスト★
# =========================================================
MUSIC_LIST = {
    "radio1": "https://www.dropbox.com/scl/fi/72rdzsrcf0w3r1yhh3xuf/1.mp3?rlkey=0onnn1qpyfbvphagau524xtek&st=g6b4575x&raw=1",
    "radio2": "https://www.dropbox.com/scl/fi/axbhrrw6xuirl037164un/2.mp3?rlkey=rhl6j1wj87gowbipprbqxpeu6&st=jnbaxma2&raw=1",
    "radio3": "https://www.dropbox.com/scl/fi/gnprgjo9x6z63g0hfx3is/3.mp3?rlkey=43k13kzp0pixe9sasnjwhndzl&st=wwmp5ioc&raw=1",
    "radio4": "https://www.dropbox.com/scl/fi/g80458pau92ghd0mg06b1/4.mp3?rlkey=5jtalg8xfv1i4793i3chg3aob&st=ed1lhijf&raw=1",
    "radio5": "https://www.dropbox.com/scl/fi/7iirzw2lgmw3lhc2576pj/5.mp3?rlkey=znwofthicx8dodsc6sfnyps4z&st=f3clestp&raw=1", 
    "radio6": "https://www.dropbox.com/scl/fi/v2jeksnjx72iqbrvidtdm/6.mp3?rlkey=n4s2z50z7b0yow0o3mm3l41le&st=t7vod37g&raw=1",
    "radio7": "https://www.dropbox.com/scl/fi/ercj3jq5xninwrnxs3er8/7.mp3?rlkey=z4a8ft29mm4pb9nqegoyjc66w&st=918r3d5r&raw=1",
    "radio8": "https://www.dropbox.com/scl/fi/9bc1hmuarfb2juhcu215r/8.mp3?rlkey=yql5hqq21rkhfuuv3a1inwg68&st=39yl25gg&raw=1",
}

FFMPEG_OPTIONS = {
    'before_options': '-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5',
    'options': '-vn',
}

intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True

bot = commands.Bot(command_prefix=COMMAND_PREFIX, intents=intents)


class GuildMusicState:
    """サーバー(ギルド)ごとの再生状態を保持するクラス"""

    def __init__(self):
        self.queue: list[str] = []       # 再生待ちリスト
        self.current: str | None = None  # 現在再生中のキー名
        self.voice_client: discord.VoiceClient | None = None

    def is_playing(self) -> bool:
        return bool(self.voice_client and self.voice_client.is_playing())


# ギルドID -> GuildMusicState
music_states: dict[int, GuildMusicState] = {}


def get_state(guild_id: int) -> GuildMusicState:
    if guild_id not in music_states:
        music_states[guild_id] = GuildMusicState()
    return music_states[guild_id]


def find_music_key(keyword: str) -> str | None:
    """部分一致で音源のキーを探す"""
    keyword_lower = keyword.lower()
    
    # 完全一致
    for key in MUSIC_LIST.keys():
        if key.lower() == keyword_lower:
            return key
            
    # 部分一致
    matches = [key for key in MUSIC_LIST.keys() if keyword_lower in key.lower()]
    if len(matches) == 1:
        return matches[0]
    return None


async def ensure_voice(ctx: commands.Context) -> discord.VoiceClient | None:
    """コマンド実行者のボイスチャンネルにBotを接続する"""
    state = get_state(ctx.guild.id)

    if ctx.author.voice is None or ctx.author.voice.channel is None:
        await ctx.send("先にボイスチャンネルに参加してください。")
        return None

    channel = ctx.author.voice.channel

    try:
        if state.voice_client is None or not state.voice_client.is_connected():
            state.voice_client = await channel.connect(timeout=20.0, reconnect=True)
        elif state.voice_client.channel != channel:
            await state.voice_client.move_to(channel)
    except Exception as e:
        await ctx.send(f"ボイスチャンネル接続エラー: `{e}`")
        print(f"Voice Connection Error: {e}")
        return None

    return state.voice_client


def play_next(ctx: commands.Context):
    """再生終了時に呼ばれ、キューがあれば次の曲を再生する"""
    state = get_state(ctx.guild.id)

    if not state.queue:
        state.current = None
        return

    next_key = state.queue.pop(0)
    state.current = next_key
    url = MUSIC_LIST[next_key]

    try:
        source = discord.FFmpegPCMAudio(url, **FFMPEG_OPTIONS)
    except Exception as e:
        print(f"FFmpeg Error: {e}")
        asyncio.run_coroutine_threadsafe(ctx.send(f"音声作成エラー: `{e}`"), bot.loop)
        return

    def after_playing(error):
        if error:
            print(f"再生中エラー詳細: {error}")
            asyncio.run_coroutine_threadsafe(ctx.send(f"⚠️ 再生中にエラーが発生しました: `{error}`"), bot.loop)
        fut = asyncio.run_coroutine_threadsafe(
            _notify_and_play_next(ctx), bot.loop
        )
        try:
            fut.result()
        except Exception as e:
            print(f"次曲再生時エラー: {e}")

    try:
        if state.voice_client and state.voice_client.is_connected():
            state.voice_client.play(source, after=after_playing)
        else:
            asyncio.run_coroutine_threadsafe(ctx.send("⚠️ ボイス接続が切断されていたため再生を開始できませんでした。"), bot.loop)
    except Exception as e:
        err_msg = str(e) if str(e) else repr(e)
        print(f"play実行エラー: {err_msg}")
        asyncio.run_coroutine_threadsafe(ctx.send(f"⚠️ play実行時エラー: `{err_msg}`"), bot.loop)


async def _notify_and_play_next(ctx: commands.Context):
    state = get_state(ctx.guild.id)
    if state.queue:
        await ctx.send(f"次の曲を再生します: **{state.queue[0]}**")
    play_next(ctx)


@bot.event
async def on_ready():
    print(f"ログインしました: {bot.user} (ID: {bot.user.id})")
    print(f"登録済みラジオ数: {len(MUSIC_LIST)}")


@bot.command(name="list", help="登録されているラジオの一覧を表示します")
async def list_songs(ctx: commands.Context):
    if not MUSIC_LIST:
        await ctx.send("登録されているラジオがありません。")
        return
    listing = "\n".join(f"- {key}" for key in MUSIC_LIST.keys())
    await ctx.send(f"📻 **配信中のラジオ一覧**\n{listing}")


@bot.command(name="play", help="指定したラジオを1曲再生します(現在の再生を中断)")
async def play(ctx: commands.Context, *, keyword: str):
    vc = await ensure_voice(ctx)
    if vc is None:
        return

    key = find_music_key(keyword)
    if key is None:
        await ctx.send(f"ラジオが見つかりませんでした: `{keyword}`\n`{COMMAND_PREFIX}list` で一覧を確認してください。")
        return

    state = get_state(ctx.guild.id)
    state.queue.clear()

    if vc.is_playing() or vc.is_paused():
        vc.stop()
        state.queue.insert(0, key)
    else:
        state.queue.insert(0, key)
        play_next(ctx)
        await ctx.send(f"再生開始処理を実行中: **{key}**")
        return

    await ctx.send(f"再生を切り替えます: **{key}**")


@bot.command(name="qadd", aliases=["queue"], help="ラジオをキューに追加します")
async def qadd(ctx: commands.Context, *, keyword: str):
    key = find_music_key(keyword)
    if key is None:
        await ctx.send(f"ラジオが見つかりませんでした: `{keyword}`\n`{COMMAND_PREFIX}list` で一覧を確認してください。")
        return

    vc = await ensure_voice(ctx)
    if vc is None:
        return

    state = get_state(ctx.guild.id)
    state.queue.append(key)

    if not vc.is_playing() and not vc.is_paused():
        play_next(ctx)
        await ctx.send(f"再生開始: **{key}**")
    else:
        await ctx.send(f"キューに追加しました: **{key}**(現在 {len(state.queue)} 曲待ち)")


@bot.command(name="playall", help="登録されているラジオを全てキューに入れて順番に再生します")
async def playall(ctx: commands.Context):
    if not MUSIC_LIST:
        await ctx.send("再生できるラジオがありません。")
        return

    vc = await ensure_voice(ctx)
    if vc is None:
        return

    state = get_state(ctx.guild.id)
    keys = list(MUSIC_LIST.keys())
    state.queue.extend(keys)

    if not vc.is_playing() and not vc.is_paused():
        play_next(ctx)

    await ctx.send(f"{len(keys)} 件のラジオをキューに追加しました。順番に再生します。")


@bot.command(name="skip", help="今のラジオをスキップして次の曲を再生します")
async def skip(ctx: commands.Context):
    state = get_state(ctx.guild.id)
    if state.voice_client and (state.voice_client.is_playing() or state.voice_client.is_paused()):
        state.voice_client.stop()
        await ctx.send("スキップしました。")
    else:
        await ctx.send("現在再生中のラジオがありません。")


@bot.command(name="pause", help="再生を一時停止します")
async def pause(ctx: commands.Context):
    state = get_state(ctx.guild.id)
    if state.voice_client and state.voice_client.is_playing():
        state.voice_client.pause()
        await ctx.send("一時停止しました。")
    else:
        await ctx.send("再生中のラジオがありません。")


@bot.command(name="resume", help="一時停止した再生を再開します")
async def resume(ctx: commands.Context):
    state = get_state(ctx.guild.id)
    if state.voice_client and state.voice_client.is_paused():
        state.voice_client.resume()
        await ctx.send("再生を再開しました。")
    else:
        await ctx.send("一時停止中のラジオがありません。")


@bot.command(name="stop", help="再生を停止してキューをクリアします")
async def stop(ctx: commands.Context):
    state = get_state(ctx.guild.id)
    state.queue.clear()
    if state.voice_client:
        state.voice_client.stop()
    state.current = None
    await ctx.send("停止してキューをクリアしました。")


@bot.command(name="nowplaying", aliases=["np"], help="現在再生中のラジオを表示します")
async def nowplaying(ctx: commands.Context):
    state = get_state(ctx.guild.id)
    if state.current:
        remaining = len(state.queue)
        await ctx.send(f"再生中: **{state.current}**(待ち {remaining} 曲)")
    else:
        await ctx.send("現在再生中のラジオはありません。")


@bot.command(name="leave", help="ボイスチャンネルから切断します")
async def leave(ctx: commands.Context):
    state = get_state(ctx.guild.id)
    if state.voice_client:
        await state.voice_client.disconnect()
        state.voice_client = None
        state.queue.clear()
        state.current = None
        await ctx.send("切断しました。")
    else:
        await ctx.send("ボイスチャンネルに接続していません。")


if __name__ == "__main__":
    TOKEN = os.getenv('DISCORD_TOKEN')
    if TOKEN:
        bot.run(TOKEN)
    else:
        print("エラー: DISCORD_TOKEN が設定されていません。")
