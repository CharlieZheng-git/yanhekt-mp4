# 延河课堂录播保存为 MP4

把北京理工大学[延河课堂](https://www.yanhekt.cn/recordCourse)中**获准下载**的一路录播保存到本机。可以先看分段数和预计时长，再决定是否下载。脚本用 Python 读取普通 HLS 点播列表，按顺序接收 TS 分段，再交给 FFmpeg 封装为 MP4，无需重新编码。

> 非官方工具。请先确认课程允许离线保存。能在线观看并不代表可以下载或传播。若页面显示“暂无当前课程权限”，请联系任课教师获取授权或原文件。

## 快速开始

准备 [Python 3.10 或更新版本](https://www.python.org/downloads/) 和 [FFmpeg](https://ffmpeg.org/download.html)。脚本只使用 Python 标准库。下载本仓库的 [yanhekt.py](yanhekt.py)，在文件所在目录打开终端。

```sh
python --version
ffmpeg -version
```

Windows 上可将 `python` 换成 `py -3`，macOS 和 Linux 上可换成 `python3`。只有保存 MP4 时才需要 FFmpeg，请把它所在的目录加入 PATH。

### 1. 选对课次和画面

在录播课堂中核对**授课教师、学期、上课日期**。同一门课可能有多个教学班。需要最新一节时，打开“课程视频”，选择倒序，查看第一条可播放记录的日期。平台或教师已经提供下载文件时，直接使用该文件即可。

对于允许保存、使用普通 HLS 播放的录播，可在 Chrome 中这样找到对应的媒体列表。

1. 打开该节录播，按 F12 打开开发者工具，切换到 **Network（网络）**。
2. 选择 **All（全部）**，在过滤栏输入 `m3u8`，刷新播放页。必要时点一下播放。部分列表会归类为 Fetch/XHR，只看 Media 可能会漏掉。
3. 在状态为 200 的请求中，找到所需画面。打开 **Response（响应）**，确认开头为 `#EXTM3U`，里面有 `#EXTINF` 和相对文件名，且包含 `#EXT-X-ENDLIST`。
4. 右键该行，选择 **Copy → Copy URL（复制网址）**。只复制这一条请求的网址。浏览器地址栏中的课程页、课次页和单独的 `.ts` 文件都不能用作输入。

| 想保存的画面 | 常见列表名 | 建议输出名 |
| --- | --- | --- |
| 讲台电脑、PPT 或操作演示 | `VGA.m3u8` | `screen.mp4` |
| 教室摄像机、教师或板书 | `Video1.m3u8` | `classroom.mp4` |

名称可能因教室而异。每次运行保存一路，需要两路就分别复制对应链接、使用不同文件名运行两次。

### 2. 先核对时长

```sh
python yanhekt.py --check
```

**等程序出现提示后再粘贴链接并回车。** 输入时屏幕不显示字符，这是正常的。检查模式只请求列表，不下载任何视频分段。它不能保证后续分段都可访问。

例如，离线测试使用的四秒样例会显示

```text
共 4 段，预计时长 00:00:04
```

### 3. 保存并验收

```sh
python yanhekt.py -o screen.mp4
```

按提示粘贴对应链接。请预留约两倍成片大小的磁盘空间，输出目录需已存在。下载过程中可按 Ctrl+C 取消。脚本在临时目录完成封装后才创建目标文件，已有同名文件会保留。

完成后请检查开头、中间和末尾的画面与声音，并将总时长与播放页对照。脚本保留第一条视频和第一条可用音轨，源里没有音轨时输出会是无声视频。若同时安装了 FFprobe，可查看编码和时长。

```sh
ffprobe -v error -show_entries stream=codec_type,codec_name,width,height:format=duration -of json screen.mp4
```

## 支持范围与常见问题

| 情况 | 处理方式 |
| --- | --- |
| 看不到课次或收到 HTTP 401、403 | 脚本停止。回到课程页确认访问和保存权限。已获授权但链接过期时，从原页面重新获取有效链接。 |
| 找不到列表，或列表里只有其他 `.m3u8` 地址 | 当前脚本只接受直接列出 TS 分段的媒体列表。请查看是否有符合条件的媒体列表，或向教师索取文件。 |
| 提示密钥标记、直播、字节范围或其他不支持的格式 | 仅支持无加密、已结束、同目录相对 TS 文件名的普通点播列表。暂不处理 DRM、直播、分片 MP4 和不连续时间轴。 |
| 连接中断、分段不完整 | 临时连接故障会有限重试。若仍失败，任务终止，不跳过坏段。下次运行从头开始。 |
| FFmpeg 封装失败 | 检查可用空间和源编码的 MP4 兼容性。Windows 建议使用本地磁盘，其他系统的目标目录需支持硬链接。 |

## 链接与隐私

- 媒体链接可能包含临时授权信息。只在自己的终端提示中粘贴，用完后清除剪贴板中的条目。请勿分享链接、HAR、Cookie、截图或完整网络日志。
- 脚本不读取浏览器资料、账号密码或登录凭据。它只向 `cvideo.yanhekt.cn` 发起 HTTPS 请求，不跟随重定向。对列表指定的同目录分段，沿用原链接的查询参数。它不生成签名，也不尝试申请额外权限。
- 完整链接不会写入文件、打印到进度日志或传给 FFmpeg。脚本不替你清理系统剪贴板历史。下载的原始媒体仍可能含有水印、声音或身份信息，务必妥善保管。
- 反馈问题时只需提供操作系统、Python 和 FFmpeg 版本、错误类别，以及能复现问题的虚构样例。

## 离线测试

下载 [测试文件](test_yanhekt.py) 并与脚本放在同一目录，运行

```sh
python -m unittest -v
```

测试使用模拟响应，无需登录或访问学校服务器。安装带有 `libx264` 和 AAC 编码器的 FFmpeg 后，测试还会生成四秒合成音视频，模拟接收四个分段，封装并解码检查两条流和全部 100 帧。没有 FFmpeg 时会跳过这一项。

## 参考

课件与摄像机分开选择的用法参考了北理工社区的 [Yanhekt Downloader](https://github.com/bit-admin/Yanhekt-downloader-electron) 和 [AutoSlides](https://github.com/bit-admin/Yanhekt-AutoSlides) 项目说明。本仓库独立实现，仅提供单路点播保存。

浏览器操作见 [Chrome 网络面板文档](https://developer.chrome.com/docs/devtools/network/reference/)。列表格式和封装原理可查阅 [HLS 规范](https://www.rfc-editor.org/rfc/rfc8216.html#section-4.3.3.4) 和 [FFmpeg Streamcopy](https://ffmpeg.org/ffmpeg.html#Streamcopy)。
