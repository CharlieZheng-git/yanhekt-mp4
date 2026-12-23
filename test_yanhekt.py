from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, call, patch

import yanhekt as yh


BASE = "https://cvideo.yanhekt.cn"
PATH = "/demo/screen.m3u8"
MARKER = "fictional-marker"
HEADER = "#EXTM3U\n#EXT-X-TARGETDURATION:6\n"
PART = "#EXTINF:5.25,\nscreen0.ts\n"
END = "#EXT-X-ENDLIST\n"


class ParserTests(unittest.TestCase):
    def reject(self, parser, value):
        with self.assertRaises(yh.Error) as caught:
            parser(value)
        message = str(caught.exception)
        self.assertNotIn("://", message)
        self.assertNotIn(MARKER, message)

    def test_vod(self):
        text = HEADER + PART + "#EXTINF:2,\nscreen1.ts\n" + END
        expected = [(5.25, "screen0.ts"), (2.0, "screen1.ts")]
        self.assertEqual(yh.parse_playlist(text), expected)
        self.assertEqual(yh.parse_playlist(text.replace("\n", "\r\n")), expected)

    def test_invalid_structure(self):
        for text in (
            PART + END,
            HEADER + PART,
            HEADER + "screen0.ts\n" + END,
            HEADER + PART + "screen1.ts\n" + END,
            HEADER + '#EXT-X-KEY:METHOD=AES-128,URI="demo.key"\n' + PART + END,
            HEADER + "#EXTINF:5,\n#EXT-X-BYTERANGE:32@0\nscreen0.ts\n" + END,
        ):
            with self.subTest(text=text):
                self.reject(yh.parse_playlist, text)

    def test_invalid_duration(self):
        for duration in ("", "abc", "0", "-2", "nan", "inf", "-inf", "1e999"):
            with self.subTest(duration=duration):
                self.reject(yh.parse_playlist, HEADER + PART.replace("5.25", duration) + END)

    def test_unsafe_segment(self):
        for name in (
            "../clip.ts", "sub/clip.ts", "/clip.ts", r"..\clip.ts",
            "https://example.invalid/clip.ts?demo=" + MARKER, "//example.invalid/clip.ts",
        ):
            with self.subTest(name=name):
                self.reject(yh.parse_playlist, HEADER + PART.replace("screen0.ts", name) + END)

    def test_playlist_url(self):
        yh.parse_url(BASE + PATH)
        yh.parse_url(BASE + PATH + "?demo=one&sample=two")

    def test_invalid_url(self):
        for url in (
            "http://cvideo.yanhekt.cn" + PATH,
            "https://example.invalid" + PATH,
            BASE + ".example.invalid" + PATH,
            "https://demo:@cvideo.yanhekt.cn" + PATH,
            BASE + "/demo/../screen.m3u8",
            BASE + "/demo/%2e%2e/screen.m3u8",
            BASE + PATH + "#fragment",
        ):
            with self.subTest(url=url):
                self.reject(yh.parse_url, url + "?demo=" + MARKER)


def response(data=b"", status=200):
    result = BytesIO(data)
    result.status = status
    result.length = len(data)
    result.getheader = lambda name: None
    return result


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.conn = Mock()
        self.url = BASE + PATH + "?demo=" + MARKER
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name) / "sample.mp4"
        patcher = patch.object(yh.http.client, "HTTPSConnection", return_value=self.conn)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_check_only(self):
        self.conn.getresponse.return_value = response((HEADER + PART + END).encode())
        with redirect_stdout(StringIO()) as log:
            yh.save(self.url, None)
        self.assertNotIn(MARKER, log.getvalue())
        self.assertIn("00:00:05", log.getvalue())
        self.conn.request.assert_called_once_with("GET", PATH + "?demo=" + MARKER)

    def test_access_denied_and_redirect(self):
        for code in (301, 302, 401, 403, 404, 429):
            with self.subTest(code=code):
                self.conn.reset_mock()
                self.conn.getresponse.return_value = response(MARKER.encode(), code)
                with self.assertRaises(yh.Error) as caught:
                    yh.save(self.url, None)
                self.assertEqual(self.conn.request.call_count, 1)
                self.assertNotIn(MARKER, str(caught.exception))

    def test_existing_output(self):
        self.output.write_bytes(b"keep")
        with self.assertRaises(yh.Error):
            yh.save(self.url, self.output)
        self.assertEqual(self.output.read_bytes(), b"keep")
        self.conn.request.assert_not_called()

    @patch.object(yh.time, "sleep")
    def test_transient_error(self, sleep):
        self.conn.getresponse.side_effect = [response(status=503), response(b"ok")]
        self.assertEqual(yh.read_media(self.conn, PATH, 10), b"ok")
        sleep.assert_called_once_with(1)

    @patch.object(yh, "find_ffmpeg", return_value="unused")
    def test_bad_segment_cleanup(self, _):
        self.conn.getresponse.side_effect = [
            response((HEADER + PART + END).encode()), response(b"<html>error</html>"),
        ]
        with redirect_stdout(StringIO()), self.assertRaises(yh.Error):
            yh.save(self.url, self.output)
        self.assertEqual(list(self.output.parent.iterdir()), [])

    def test_synthetic_video(self):
        try:
            exe = yh.find_ffmpeg()
        except yh.Error:
            self.skipTest("未安装 FFmpeg，跳过合成视频测试")
        folder = self.output.parent
        base = [exe, "-nostdin", "-loglevel", "error", "-xerror"]
        subprocess.run(base + [
            "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=440", "-t", "4",
            "-c:v", "libx264", "-g", "25", "-c:a", "aac",
            "-f", "hls", "-hls_time", "1", "-hls_playlist_type", "vod", "screen.m3u8",
        ], cwd=folder, check=True)
        names = ["screen.m3u8"] + [f"screen{i}.ts" for i in range(4)]
        self.conn.getresponse.side_effect = [response((folder / n).read_bytes()) for n in names]
        with redirect_stdout(StringIO()) as log:
            yh.save(self.url, self.output)
        self.assertNotIn(MARKER, log.getvalue())
        self.assertEqual(self.conn.request.call_args_list, [
            call("GET", "/demo/" + n + "?demo=" + MARKER) for n in names
        ])
        decoded = subprocess.run(base + [
            "-i", str(self.output), "-map", "0:v:0", "-map", "0:a:0",
            "-progress", "pipe:1", "-f", "null", "-",
        ], check=True, stdout=subprocess.PIPE, text=True)
        self.assertIn("frame=100", decoded.stdout.splitlines())


if __name__ == "__main__":
    unittest.main()
