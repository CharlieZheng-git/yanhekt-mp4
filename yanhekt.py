"""把获准保存的延河课堂普通 HLS 点播流封装为 MP4。Python 3.10+。"""

import argparse
import getpass
import http.client
import math
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlsplit
import warnings


HOST = "cvideo.yanhekt.cn"
MAX_PLAYLIST = 2 * 1024**2
MAX_SEGMENT = 64 * 1024**2


class Error(Exception):
    """可安全显示的错误，不包含用户输入或服务器响应正文。"""


def parse_url(url: str) -> str:
    invalid = Error("请使用延河课堂视频服务器上的 HTTPS 媒体列表地址。")
    if (not url.isascii() or not url.isprintable() or len(url) > 16384
            or any(char in url for char in (" ", "#", "\\"))):
        raise invalid
    try:
        parts = urlsplit(url)
    except ValueError:
        raise invalid from None
    if parts.scheme != "https" or parts.netloc != HOST:
        raise invalid
    name = r"[A-Za-z0-9_~-][A-Za-z0-9_.~-]*"
    if not re.fullmatch(rf"/(?:{name}/)*{name}\.m3u8", parts.path):
        raise invalid
    return parts.path + (("?" + parts.query) if parts.query else "")


def parse_playlist(text: str) -> list[tuple[float, str]]:
    lines = [line.strip() for line in text.lstrip("\ufeff").splitlines() if line.strip()]
    if not lines or lines[0] != "#EXTM3U":
        raise Error("未收到有效的 M3U8 媒体列表。")
    if any(s.startswith(("#EXT-X-KEY", "#EXT-X-SESSION-KEY")) for s in lines):
        raise Error("列表含密钥标记，已停止。")
    if "#EXT-X-ENDLIST" not in lines:
        raise Error("请使用已结束的点播媒体列表，不支持直播或主列表。")
    items = []
    duration = None
    for line in lines[1:]:
        if line.startswith("#EXTINF:"):
            value = line.removeprefix("#EXTINF:").split(",", 1)[0]
            if duration is not None or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
                raise Error("分段时长格式异常。")
            duration = float(value)
            if not math.isfinite(duration) or not 0 < duration <= 86400:
                raise Error("分段时长超出范围。")
        elif line.startswith("#"):
            if line.startswith("#EXT") and line.split(":", 1)[0] not in {
                "#EXT-X-VERSION", "#EXT-X-TARGETDURATION", "#EXT-X-MEDIA-SEQUENCE",
                "#EXT-X-PLAYLIST-TYPE", "#EXT-X-PROGRAM-DATE-TIME",
                "#EXT-X-INDEPENDENT-SEGMENTS", "#EXT-X-ALLOW-CACHE", "#EXT-X-ENDLIST",
            }:
                raise Error("暂不支持此播放列表的扩展标记。")
        else:
            if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*\.ts", line):
                raise Error("只接受同目录下的相对 TS 文件名。")
            if duration is None:
                raise Error("分段缺少时长。")
            items.append((duration, line))
            duration = None
    if not items or duration is not None:
        raise Error("媒体列表为空或不完整。")
    return items


def read_media(conn, target: str, limit: int) -> bytes:
    """直连固定主机。仅对临时故障做有限重试，拒绝重定向。"""
    for attempt in range(3):
        delay = attempt + 1
        try:
            conn.request("GET", target)
            with conn.getresponse() as response:
                status = response.status
                if status in (401, 403):
                    raise Error(f"HTTP {status}，无权访问或链接已过期，请在课程页核对权限。")
                if status in (429, 502, 503, 504) and attempt < 2:
                    wait = response.getheader("Retry-After")
                    if wait is not None:
                        if not re.fullmatch(r"[0-9]{1,2}", wait) or int(wait) > 30:
                            raise Error(f"HTTP {status}，服务器要求稍后重试。")
                        delay = max(delay, int(wait))
                    elif status == 429:
                        raise Error("HTTP 429，请稍后再试。")
                    raise ConnectionError
                if response.status != 200:
                    raise Error(f"服务器返回 HTTP {response.status}，已停止。")
                expected = response.length
                if expected is not None and expected > limit:
                    raise Error("响应超过大小限制。")
                data = response.read(limit + 1)
                if len(data) > limit:
                    raise Error("响应超过大小限制。")
                if expected is not None and len(data) != expected:
                    raise ConnectionError
                return data
        except ssl.SSLError:
            raise Error("TLS 连接失败，请检查证书和系统时间。") from None
        except (OSError, http.client.HTTPException):
            conn.close()
            if attempt == 2:
                raise Error("网络连接中断，请检查网络后重试。") from None
            time.sleep(delay)


def download(conn, target: str, items: list[tuple[float, str]], dest: Path):
    path, mark, query = target.partition("?")
    directory = path.rsplit("/", 1)[0]
    with dest.open("xb") as stream:
        for i, (_, name) in enumerate(items, 1):
            # 仅对列表列出的同目录文件沿用原请求的查询串。
            data = read_media(conn, f"{directory}/{name}{mark}{query}", MAX_SEGMENT)
            if not data or len(data) % 188 or data[::188] != b"\x47" * (len(data) // 188):
                raise Error(f"第 {i} 段不是完整的标准 MPEG-TS 数据。")
            stream.write(data)
            print(f"\r分段 {i}/{len(items)}   已接收 {stream.tell()/1024**2:.1f} MiB",
                  end="", flush=True)
    print()


def find_ffmpeg() -> str:
    # 只按 PATH 中的绝对目录查找，避免 Windows 默认优先执行工作目录下的文件。
    name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    for folder in os.get_exec_path():
        path = Path(folder) / name
        if path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
            return str(path)
    raise Error("找不到 FFmpeg，请先确认 ffmpeg -version 可运行。")


def remux(ffmpeg: str, src: Path, dest: Path):
    # FFmpeg 只接触本地 TS。去掉输入元数据，保留第一条视频及可选音轨。
    args = [
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror", "-n",
        "-protocol_whitelist", "file", "-f", "mpegts", "-i", str(src),
        "-map", "0:v:0", "-map", "0:a:0?", "-map_metadata", "-1", "-c", "copy",
        "-movflags", "+faststart", "-f", "mp4", str(dest),
    ]
    result = subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode or not dest.is_file() or not dest.stat().st_size:
        raise Error("封装失败，请确认 FFmpeg 支持源编码且本地空间充足。")


def save(url: str, output: Path | None):
    target = parse_url(url)
    if output is not None:
        if output.suffix.lower() != ".mp4" or not output.parent.is_dir():
            raise Error("请指定已存在目录下的 .mp4 文件名。")
        if output.exists() or output.is_symlink():
            raise Error("目标文件已存在，请换一个文件名。")
        ffmpeg = find_ffmpeg()
    conn = http.client.HTTPSConnection(HOST, timeout=30)
    try:
        raw = read_media(conn, target, MAX_PLAYLIST)
        try:
            items = parse_playlist(raw.decode("utf-8-sig"))
        except UnicodeDecodeError:
            raise Error("列表编码异常，请确认复制的是媒体列表。") from None
        minutes, seconds = divmod(round(sum(t for t, _ in items)), 60)
        print(f"共 {len(items)} 段，预计时长 {minutes//60:02}:{minutes%60:02}:{seconds:02}")
        if output is None:
            return
        with TemporaryDirectory(dir=output.parent.absolute(), prefix=".yanhekt-") as tmp:
            ts = Path(tmp) / "input.ts"
            mp4 = Path(tmp) / "ready.mp4"
            download(conn, target, items, ts)
            print("正在本地封装 MP4…")
            remux(ffmpeg, ts, mp4)
            # 同一文件系统上原子创建目标，不覆盖其他进程刚写入的文件。
            if os.name == "nt":
                os.rename(mp4, output)
            else:
                os.link(mp4, output)
        print("已保存，请核对时长和声音。")
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="只读取列表，显示分段数与时长")
    mode.add_argument("-o", "--output", type=Path, help="新 MP4 文件名")
    args = parser.parse_args()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            url = getpass.getpass("粘贴有权保存的媒体列表链接（输入隐藏），然后回车 > ")
        save(url.strip(), args.output)
    except (getpass.GetPassWarning, EOFError):
        print("请使用支持隐藏输入的本机终端。", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n已取消。", file=sys.stderr)
        return 130
    except Error as exc:
        print(f"\n{exc}", file=sys.stderr)
        return 1
    except OSError:
        print("\n本地操作失败，请检查 FFmpeg、磁盘空间和输出目录权限。", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
