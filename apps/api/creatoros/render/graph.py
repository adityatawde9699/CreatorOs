"""FFmpeg filter graphs and command lines for vertical renders. Pure functions, unit-tested
as strings: no I/O here."""

import re
from dataclasses import dataclass

from creatoros.render.captions import HEIGHT, WIDTH
from creatoros.render.settings import RenderSettings

FPS = 30
TARGET_LUFS = -14.0
LIMIT_DBFS = -2.0  # limiter ceiling, checked at 4x oversampling (so close to true peak)
MAX_GAIN_DB = 40.0
GAIN_TOLERANCE_LU = 0.2
AUDIO_RATE = 48_000
_BASE = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-loglevel", "error"]


@dataclass(frozen=True)
class FaceCrop:
    commands: str  # path of the sendcmd script
    width: int  # crop size in source pixels
    height: int
    first_x: int


def _num(x: float) -> str:
    return f"{x:.4f}".rstrip("0").rstrip(".")


def escape_path(path: str) -> str:
    """A file path as a filter option value (inside single quotes)."""
    return path.replace("\\", "\\\\").replace("'", r"'\''").replace(":", r"\:")


def video_chain(s: RenderSettings, face: FaceCrop | None = None) -> str:
    """Filters from the source video [0:v] to an unlabelled 1080x1920 frame stream [base]."""
    size = f"{WIDTH}:{HEIGHT}"
    if s.template == "face":
        # The crop's left edge is moved frame by frame by a sendcmd script (render/faces.py).
        assert face is not None, "the face layout needs its camera path"
        return (
            f"[0:v]sendcmd=f='{escape_path(face.commands)}',"
            f"crop=w={face.width}:h={face.height}:x={face.first_x}:y=(ih-{face.height})/2,"
            f"scale={size}:flags=lanczos,setsar=1,fps={FPS}[base]"
        )
    if s.template == "center":
        cw, ch = "min(iw\\,ih*9/16)", "min(ih\\,iw*16/9)"
        return (
            f"[0:v]crop=w='{cw}':h='{ch}':x='(iw-{cw})*{_num(s.focus_x)}':y='(ih-{ch})/2',"
            f"scale={size}:flags=lanczos,setsar=1,fps={FPS}[base]"
        )
    if s.template == "blur":
        return (
            "[0:v]split=2[bgsrc][fgsrc];"
            f"[bgsrc]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,"
            f"boxblur=10:2,scale={size}[bg];"
            f"[fgsrc]scale={size}:force_original_aspect_ratio=decrease:flags=lanczos[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps={FPS}[base]"
        )
    if s.template == "split":
        top_h = int(HEIGHT * s.top_share) // 2 * 2
        bottom_h = HEIGHT - top_h

        def area(label: str, r: object, h: int) -> str:
            assert hasattr(r, "x")
            x, y, w, hh = (_num(v) for v in (r.x, r.y, r.w, r.h))  # type: ignore[attr-defined]
            return (
                f"[{label}src]crop=w=iw*{w}:h=ih*{hh}:x=iw*{x}:y=ih*{y},"
                f"scale={WIDTH}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop={WIDTH}:{h}[{label}]"
            )

        return (
            "[0:v]split=2[topsrc][bottomsrc];"
            f"{area('top', s.top, top_h)};{area('bottom', s.bottom, bottom_h)};"
            f"[top][bottom]vstack=inputs=2,setsar=1,fps={FPS}[base]"
        )
    # audio: a plain background with the clip's waveform across the middle
    colour = "0x" + s.background.lstrip("#")
    return (
        f"color=c={colour}:s={WIDTH}x{HEIGHT}:r={FPS}[bgc];"
        f"[wavesrc]showwaves=s={WIDTH}x480:mode=cline:rate={FPS}:colors=0xE8EDF2,format=yuva420p[waves];"
        f"[bgc][waves]overlay=0:(H-h)/2:shortest=1,setsar=1[base]"
    )


def level_chain(gain_db: float) -> str:
    """A fixed gain, then a peak limiter run at 192 kHz so inter-sample peaks are caught.
    Unlike loudnorm's dynamic mode, this never pumps and lands on the measured target."""
    ceiling = 10 ** (LIMIT_DBFS / 20)
    return (
        f"volume={_num(gain_db)}dB,aresample=192000,"
        f"alimiter=limit={_num(ceiling)}:attack=1:release=60:level=false,"
        f"aresample={AUDIO_RATE}"
    )


def audio_chain(gain_db: float, source: str = "0:a") -> str:
    return f"[{source}]{level_chain(gain_db)}[aout]"


def filter_graph(
    s: RenderSettings, ass_path: str | None, gain_db: float, face: FaceCrop | None = None
) -> str:
    video = video_chain(s, face)
    if ass_path:
        video += f";[base]ass=filename='{escape_path(ass_path)}',format=yuv420p[vout]"
    else:
        video += ";[base]format=yuv420p[vout]"
    if s.template == "audio":  # the waveform and the soundtrack both read the audio
        return "[0:a]asplit=2[wavesrc][asrc];" + video + ";" + audio_chain(gain_db, "asrc")
    return video + ";" + audio_chain(gain_db)


def _seek(src: str, start: float, duration: float) -> list[str]:
    # Input seeking, re-encoded: frame-accurate and fast on long files.
    return ["-ss", _num(start), "-t", _num(duration), "-i", src]


def measure_command(src: str, start: float, duration: float, gain_db: float) -> list[str]:
    """Loudness of the clip's audio after `level_chain(gain_db)`: an ebur128 summary on stderr.
    Audio only, so it runs many times faster than real time."""
    return [
        "ffmpeg",
        "-hide_banner",
        "-nostdin",
        "-nostats",
        "-loglevel",
        "info",
        *_seek(src, start, duration),
        "-map",
        "0:a:0",
        "-vn",
        "-af",
        f"{level_chain(gain_db)},ebur128=peak=true",
        "-f",
        "null",
        "-",
    ]


def next_gain(gain_db: float, measured_lufs: float) -> float | None:
    """The next gain to try, or None when `measured_lufs` is on target."""
    if measured_lufs < -70:
        raise ValueError("the clip is silent")
    miss = TARGET_LUFS - measured_lufs
    if abs(miss) <= GAIN_TOLERANCE_LU:
        return None
    return round(min(MAX_GAIN_DB, gain_db + miss), 2)


def render_command(
    src: str,
    dst: str,
    s: RenderSettings,
    start: float,
    duration: float,
    *,
    ass_path: str | None,
    gain_db: float,
    face: FaceCrop | None = None,
) -> list[str]:
    """The render: 1080x1920 H.264 High + AAC 48 kHz stereo, +faststart, progress on stdout."""
    return [
        *_BASE,
        "-progress",
        "pipe:1",
        "-nostats",
        *_seek(src, start, duration),
        "-filter_complex",
        filter_graph(s, ass_path, gain_db, face),
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-profile:v",
        "high",
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(FPS),
        "-g",
        str(FPS * 2),
        "-c:a",
        "aac",
        "-b:a",
        "160k",
        "-ar",
        str(AUDIO_RATE),
        "-ac",
        "2",
        "-t",
        _num(duration),
        "-movflags",
        "+faststart",
        "-f",
        "mp4",
        dst,
    ]


def loudness_command(path: str) -> list[str]:
    """Integrated loudness and true peak of a finished render (ebur128 summary on stderr)."""
    return [
        "ffmpeg",
        "-hide_banner",
        "-nostdin",
        "-nostats",
        "-loglevel",
        "info",
        "-i",
        path,
        "-map",
        "0:a:0",
        "-af",
        "ebur128=peak=true",
        "-f",
        "null",
        "-",
    ]


def parse_ebur128(stderr: str) -> tuple[float, float]:
    """(integrated LUFS, true peak dBTP) from the ebur128 summary."""
    summary = stderr[stderr.rfind("Summary:") :]
    i = re.search(r"I:\s+(-?[\d.]+|-inf)\s+LUFS", summary)
    peak = re.search(r"Peak:\s+(-?[\d.]+|-inf)\s+dBFS", summary)
    if not i or not peak:
        raise ValueError("ebur128 printed no summary")
    return float(i.group(1)), float(peak.group(1))
