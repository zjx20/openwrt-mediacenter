"""PulseAudio 客户端环境变量工具。

TTS ducking 完全靠系统层 module-role-ducking 按 sink-input 的 ``media.role``
匹配（见 README「TTS ducking」一节）。应用托管的每个发声子进程都必须带上
自己的 role，否则它不会被压低。

给子进程打 role 有两种方式：
- 程序自身支持（mpd 的 ``media_role`` 配置项）；
- libpulse 通用的 ``PULSE_PROP`` 环境变量：任何 libpulse 客户端在建立连接时
  都会解析它并合并进 client proplist，服务端再把 client proplist 合并进该
  客户端创建的 sink-input，因此对不支持自定义 proplist 的程序（如 shairport-sync，
  其 ``audio_pa.c`` 只读 ``pa.server`` / ``pa.application_name`` / ``pa.sink``）
  同样生效。

这里统一封装第二种方式，供 mpv（audio/player.py）和 shairport-sync
（airplay/receiver.py）共用，避免两处各自拼字符串。
"""

MEDIA_ROLE_KEY = "media.role"


def pulse_prop_with_role(current: str | None, role: str) -> str:
    """返回带 ``media.role=<role>`` 的 ``PULSE_PROP`` 值。

    ``current`` 是父进程环境里已有的 ``PULSE_PROP``（可为空）；其中已有的
    ``media.role=`` 项会被替换，其余属性原样保留。
    """
    parts = [
        item
        for item in (current or "").split()
        if not item.startswith(f"{MEDIA_ROLE_KEY}=")
    ]
    parts.append(f"{MEDIA_ROLE_KEY}={role}")
    return " ".join(parts)


def env_with_media_role(env: dict[str, str], role: str) -> dict[str, str]:
    """复制 ``env`` 并写入带 ``media.role=<role>`` 的 ``PULSE_PROP``。"""
    result = dict(env)
    result["PULSE_PROP"] = pulse_prop_with_role(env.get("PULSE_PROP"), role)
    return result
import asyncio
import re


class PulseAudioError(RuntimeError):
    """PulseAudio (pactl) 操作失败。"""


async def _run_pactl(*args: str) -> str:
    proc = await asyncio.create_subprocess_exec(
        "pactl",
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        err = stderr.decode("utf-8", errors="replace").strip()
        raise PulseAudioError(f"pactl {' '.join(args)} 失败 (rc={proc.returncode}): {err}")
    return stdout.decode("utf-8", errors="replace").strip()


def parse_sink_volume_percent(output: str) -> int:
    """从 ``pactl get-sink-volume`` 输出中解析平均音量百分比。"""
    matches = re.findall(r"(\d+)%", output)
    if not matches:
        raise PulseAudioError(f"无法解析音量输出: {output!r}")
    values = [int(m) for m in matches]
    return round(sum(values) / len(values))


def parse_sink_mute(output: str) -> bool:
    """从 ``pactl get-sink-mute`` 输出中解析静音状态。"""
    lower = output.lower()
    if "yes" in lower:
        return True
    if "no" in lower:
        return False
    raise PulseAudioError(f"无法解析静音输出: {output!r}")


async def get_sink_volume(sink: str | None = None) -> dict:
    """读取 PulseAudio sink 当前音量与静音状态。"""
    target = sink or "@DEFAULT_SINK@"
    actual_sink = sink or await _run_pactl("get-default-sink")
    vol_out = await _run_pactl("get-sink-volume", target)
    mute_out = await _run_pactl("get-sink-mute", target)
    return {
        "sink": actual_sink,
        "volume": parse_sink_volume_percent(vol_out),
        "muted": parse_sink_mute(mute_out),
    }


async def set_sink_volume(
    volume: int | None = None,
    sink: str | None = None,
    mute: bool | None = None,
) -> dict:
    """设置 PulseAudio sink 音量（0-150%）和/或静音状态。"""
    if volume is None and mute is None:
        raise ValueError("volume 和 mute 至少需要提供一个")
    target = sink or "@DEFAULT_SINK@"
    if volume is not None:
        clamped = max(0, min(150, int(volume)))
        await _run_pactl("set-sink-volume", target, f"{clamped}%")
    if mute is not None:
        await _run_pactl("set-sink-mute", target, "1" if mute else "0")
    return await get_sink_volume(sink)
